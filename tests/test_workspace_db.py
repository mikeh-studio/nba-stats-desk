"""Single-host pilot with two account cookies, real transactions and crashed workers."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from app import workspace_db as db
from app import workspaces as ws
from tests.test_workspaces import pilot, task  # noqa: F401


@pytest.fixture
def durable(pilot, monkeypatch, tmp_path):  # noqa: F811
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("NBA_WORKSPACES", "sqlite")
    monkeypatch.setenv("NBA_WORKSPACE_DIR", str(root))
    monkeypatch.setenv("NBA_WORKSPACE_SECRET", "a" * 32)
    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    policy = dict(
        project="fixture",
        source=os.environ["NBA_WORKSPACE_SHA256"],
        until=os.environ["NBA_WORKSPACE_UNTIL"],
        members=["alice", "bob"],
        writes=True,
    )
    (root / "access.json").write_text(json.dumps(policy))
    return pilot


def mutate(**changes):
    path = db.directory() / "access.json"
    path.write_text(json.dumps({**json.loads(path.read_bytes()), **changes}))


def ticket(call, request=None):
    response = call("/grants", request or task())
    assert response.status_code == 200, response.text
    return dict(grant=response.json()["grant"])


def test_owner_scope_rotation_and_refresh(durable, monkeypatch):
    call = durable
    assert call(uid=None).status_code == 401
    assert call(uid="mallory").status_code == 404
    assert call("/grants", dict(task(), owner="bob")).status_code == 422
    body = ticket(call)
    assert call("/agent", body, uid="bob").status_code == 404
    assert call("/agent", body, cookie="alice-new").status_code == 404
    assert call("/agent", dict(body, plan={})).status_code == 422
    assert call("/grants", dict(task(), title="different")).status_code == 409
    response = call("/agent", body)
    assert response.status_code == 200, response.text
    report = response.json()
    assert "no-store" in response.headers["cache-control"]
    assert call("/agent", body).json() == report
    assert body["grant"] not in response.text
    wid = "/" + report["id"]
    assert call(wid, cookie="alice-new").json() == report
    assert call(uid="bob").json()["workspaces"] == []
    for suffix, method, payload in [
        ("", "GET", None),
        ("", "PATCH", dict(title="stolen")),
        ("", "DELETE", None),
        ("/reproduce", "POST", {}),
        ("/fork", "POST", dict(title="copy")),
        ("/propose", "POST", {}),
    ]:
        assert call(wid + suffix, payload, "bob", method).status_code == 404
    assert call(wid + "/propose", {}).json()["status"] == "private_review"
    assert call(wid + "/reproduce", {}).json()["status"] == "matched"
    assert call(wid, dict(title="renamed"), method="PATCH").status_code == 200
    assert call(wid + "/reproduce?run_id=missing", {}).status_code == 404
    child = call(wid + "/fork", dict(title="clone")).json()["id"]
    assert call("/" + child).json()["run"]["parent"] == report["run"]["id"]
    refresh = ticket(call, dict(task("refresh01"), workspace=report["id"]))
    latest = call("/agent", refresh).json()
    assert latest["run"]["changed"] is False
    assert latest["versions"] == [report["run"]["id"], latest["run"]["id"]]
    assert call(wid + "?run_id=" + report["run"]["id"]).json()["run"] == report["run"]
    assert (
        call(wid + "/reproduce?run_id=" + report["run"]["id"], {}).json()["status"]
        == "matched"
    )
    mutate(writes=False)
    assert call("/grants", task("readonly1")).status_code == 403
    assert call(wid).status_code == 200
    assert call(wid, method="DELETE").status_code == 200
    assert call(wid).status_code == 404
    with db.transaction() as conn:
        assert not conn.execute(
            "SELECT * FROM versions WHERE wid=?", (report["id"],)
        ).fetchall()
    mutate(writes=True)
    assert call("/agent", body).status_code == 404
    assert call("/" + child).status_code == 200
    mutate(source="f" * 64)
    assert call().json()["workspaces"] == []
    assert call("/" + child).status_code == 409
    monkeypatch.setenv("K_SERVICE", "scaled")
    assert not ws.enabled()


@pytest.mark.parametrize(
    "interrupt", ["cancel", "withdraw", "delete", "logout", "writes", "pause_resume"]
)
def test_inflight_isolation(durable, monkeypatch, interrupt):
    call = durable
    original = call("/agent", ticket(call)).json()
    wid = "/" + original["id"]
    body = ticket(call, dict(task("refresh02"), workspace=original["id"]))
    started, release = Event(), Event()
    calculate = ws.calculate

    def pause(source, plan):
        started.set()
        assert release.wait(20)
        return calculate(source, plan)

    monkeypatch.setattr(ws, "calculate", pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(call, "/agent", body)
        assert started.wait(15)
        try:
            assert call("/agent", body).status_code == 409
            if interrupt == "cancel":
                assert call("/cancel", body).status_code == 200
            elif interrupt == "delete":
                assert call(wid, method="DELETE").status_code == 200
            elif interrupt == "logout":
                mutate(members=["bob"])
            elif interrupt == "pause_resume":
                db.transition("readonly", 0, "operator", "b" * 64)
                reopen(1, "b" * 64)
            elif interrupt == "writes":
                mutate(writes=False)
            else:
                mutate(source="withdrawn")
        finally:
            release.set()
        assert pending.result().status_code in (403, 404, 409)
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM versions").fetchone()[0] == int(
            interrupt != "delete"
        )
        assert (
            conn.execute("SELECT count(*) FROM charges WHERE lease>0").fetchone()[0]
            == 0
        )


@pytest.mark.parametrize("stop", ["reserved", "artifact"])
def test_process_death_and_retry(durable, stop):
    body = ticket(durable)
    code = """
import os,sys
from app import workspace_db as db, workspaces as ws
ws.Principal.recheck=lambda self:None
person=ws.Principal(db.binding("alice"),"alice","alice")
def crash(*args):
    os._exit(73)
if sys.argv[1]=="reserved":
    ws.calculate=crash
elif sys.argv[1]=="artifact":
    original=db.save
    def save(*args):
        original(*args)
        crash()
    db.save=save
print(db.run(person,sys.argv[2])["run"]["id"])
"""

    def worker(mode):
        return subprocess.run(
            [sys.executable, "-c", code, mode, body["grant"]],
            text=True,
            capture_output=True,
        )

    crashed = worker(stop)
    assert crashed.returncode == 73, crashed.stderr
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM versions").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM charges").fetchone()[0] == 1
        # Recovery after a UTC date rollover must retain the original charge.
        conn.execute("UPDATE charges SET lease=0,day=day-1")
        charged_day = conn.execute("SELECT day FROM charges").fetchone()[0]
    assert ticket(durable) == body
    recovered = worker("retry")
    assert recovered.returncode == 0, recovered.stderr
    report = durable("/agent", body).json()
    assert recovered.stdout.strip() == report["run"]["id"]
    with db.transaction() as conn:
        assert conn.execute("SELECT day FROM charges").fetchone()[0] == charged_day
        assert conn.execute("SELECT count(*) FROM charges").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM versions").fetchone()[0] == 1


def test_quota_expiry_and_purge(durable):
    person = ws.Principal(db.binding("alice"), "alice", "alice")
    with db.transaction() as conn:
        db.reserve(conn, person, "first")
        db.reserve(conn, person, "second")
    body = ticket(durable)
    assert durable("/agent", body).status_code == 429
    with db.transaction() as conn:
        conn.execute("UPDATE charges SET lease=0")
    item = durable("/agent", body).json()
    wid = "/" + item["id"]
    durable(wid + "/propose", {})
    with db.transaction() as conn:
        conn.execute("UPDATE tasks SET expires=0")
        conn.execute("UPDATE versions SET expires=0")
    ws.cleanup()
    assert durable("/agent", body).status_code == 404
    assert durable("/grants", task()).status_code == 409
    assert durable(wid).status_code == 410
    assert durable().json()["workspaces"] == []
    with db.transaction() as conn:
        assert tuple(
            conn.execute("SELECT artifact,proposal FROM versions").fetchone()
        ) == (None, None)
        assert (
            conn.execute("SELECT count(*) FROM audit WHERE action='purge'").fetchone()[
                0
            ]
            == 1
        )
        conn.execute("UPDATE spaces SET expires=0")
    ws.cleanup()
    assert durable().json()["workspaces"] == []


def test_block_broad_permissions(durable):
    db.directory().chmod(0o755)
    assert durable().status_code == 503


def test_project_and_tenant_are_part_of_trust_boundary(durable, monkeypatch):
    body = ticket(durable)
    wid = durable("/agent", body).json()["id"]
    monkeypatch.setenv("NBA_FIREBASE_PROJECT_ID", "second")
    assert durable("/" + wid).status_code == 404
    mutate(project="second")
    assert durable().json()["workspaces"] == []
    assert durable("/agent", body).status_code == 404
    monkeypatch.setenv("NBA_FIREBASE_PROJECT_ID", "fixture")
    mutate(project="fixture")
    monkeypatch.setattr(
        ws.accounts,
        "_verify_cookie",
        lambda _: {"uid": "alice", "_tenant_scoped": True},
    )
    assert durable("/" + wid).status_code == 404


def test_stale_lease_cannot_publish_or_double_charge(durable, monkeypatch):
    body = ticket(durable)
    entered, release = Event(), Event()
    calc = ws.calculate

    def delayed(source, plan):
        if not entered.is_set():
            entered.set()
            assert release.wait(30)
        return calc(source, plan)

    monkeypatch.setattr(ws, "calculate", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        old = pool.submit(durable, "/agent", body)
        assert entered.wait(15)
        try:
            with db.transaction() as conn:
                conn.execute("UPDATE charges SET lease=0")
            new = durable("/agent", body)
            assert new.status_code == 200, new.text
        finally:
            release.set()
        assert old.result().status_code == 409
    assert durable("/agent", body).json() == new.json()
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM charges").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM versions").fetchone()[0] == 1


def reopen(epoch, incident, reviewer="independent"):
    import hashlib

    raw = json.dumps(
        dict(
            project="fixture",
            epoch=epoch,
            incident=incident,
            reviewer=reviewer,
            resume=True,
        )
    ).encode()
    return db.transition(
        "open", epoch, "operator", hashlib.sha256(raw).hexdigest(), raw
    )


def test_durable_stop_quarantine_and_clearance(durable):
    call = durable
    approved = ticket(call)
    wid = "/" + call("/agent", approved).json()["id"]
    pending = ticket(call, task("pending02"))
    assert db.transition("readonly", 0, "operator", "a" * 64)["epoch"] == 1
    assert call(wid).status_code == 200
    assert call("/grants", task("newgrant1"), uid="bob").status_code == 403
    with pytest.raises(db.HTTPException):
        reopen(1, "a" * 64, " OPERATOR ")
    db.transition("quarantine", 1, "operator", "b" * 64)
    for uid in ["alice", "bob"]:
        assert call(uid=uid).status_code == 403
    assert call(wid).status_code == 403
    with pytest.raises(db.HTTPException):
        reopen(1, "a" * 64)
    with pytest.raises(db.HTTPException):
        reopen(2, "a" * 64)
    assert reopen(2, "b" * 64)["epoch"] == 3
    assert call(wid).status_code == 404
    assert call().json()["workspaces"] == []
    for old in (approved, pending):
        assert call("/agent", old).status_code == 404
    assert call("/agent", ticket(call, task("freshkey1"))).status_code == 200
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM charges").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM stops").fetchone()[0] == 3
