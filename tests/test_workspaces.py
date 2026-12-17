import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

import pytest
from app import accounts
from app import workspaces as ws
from app.agent.semantic_source import snapshot_digest
from tests.test_account_ask_isolation import auth
from tests.test_api import _test_settings, build_client


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    for key in ("API_KEY", "AUTH_DOMAIN", "APP_ID", "PROJECT_ID"):
        monkeypatch.setenv("NBA_FIREBASE_" + key, "fixture")
    monkeypatch.setenv("NBA_ACCOUNT_ORIGINS", "http://localhost")
    monkeypatch.setattr(
        accounts, "_verify_cookie", lambda cookie: {"uid": cookie.split("-")[0]}
    )
    monkeypatch.setattr(ws, "store", ws.Store())
    monkeypatch.setenv("NBA_WORKSPACES", "local")
    for name in ("WEB_CONCURRENCY", *ws._SHARED_HOST_MARKERS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NBA_WORKSPACE_WRITES", "1")
    path = tmp_path / "snapshot.json"
    rows = [
        dict(
            player_id=1,
            player_name="A Example",
            game_id=f"{i:03}",
            team_abbr="AAA",
            game_date=f"2025-01-{i:02}",
            season="2024-25",
            season_type="Regular Season",
            ast=i,
            tov=2,
            fg3a=5,
            fg3m=2,
        )
        for i in range(1, 12)
    ]
    data = dict(
        rows=rows,
        sources=["synthetic"],
        coverage=[
            dict(
                season="2024-25",
                phase="Regular Season",
                rows=11,
                data_through="2025-01-11",
            )
        ],
    )
    data["sha256"] = snapshot_digest(data)
    path.write_text(json.dumps(data))
    monkeypatch.setenv("NBA_WORKSPACE_SNAPSHOT", str(path))
    monkeypatch.setenv(
        "NBA_WORKSPACE_SHA256", hashlib.sha256(path.read_bytes()).hexdigest()
    )
    monkeypatch.setenv("NBA_WORKSPACE_UNTIL", "2099-01-01T00:00:00Z")
    client = build_client(
        settings=replace(_test_settings(), agent_history_enabled=True),
        agent_client=object(),
    )

    def call(url="", body=None, uid="alice", method=None, cookie=None):
        headers = auth(uid or "alice")
        if uid is None:
            headers.pop("Cookie")
        if cookie:
            headers["Cookie"] = f"{accounts.SESSION_COOKIE}={cookie}"
        return client.request(
            method or ("GET" if body is None else "POST"),
            "/api/workspaces" + url,
            headers=headers,
            json=body,
        )

    return call


def task(key="request-01"):
    return dict(
        key=key,
        title="Guard report",
        plan=dict(
            players=[1],
            seasons=["2024-25"],
            metric="fg3_pct",
            draft=dict(name="playmaking", numerator="ast", denominator="tov"),
        ),
    )


def test_delegation_lifecycle_and_isolation(pilot, monkeypatch):
    assert pilot(uid=None).status_code == 401
    ticket = pilot("/grants", task()).json()
    assert pilot("/grants", task()).json() == ticket
    assert pilot("/grants", {**task(), "title": "Conflict"}).status_code == 409
    body = {"grant": ticket["grant"]}
    # The retry token cannot authenticate a caller or change the approved plan.
    assert pilot("/agent", body, uid=None).status_code == 401
    assert pilot("/agent", {**body, "plan": task()["plan"]}).status_code == 422
    assert pilot("/agent", body, uid="bob").status_code == 404
    assert pilot("/agent", body, cookie="alice-new").status_code == 404
    result = pilot("/agent", body)
    assert result.status_code == 200, result.text
    assert "no-store" in result.headers["cache-control"]
    report = result.json()
    wid = "/" + report["id"]
    assert ticket["grant"] not in result.text
    rows = report["run"]["artifact"]["rows"]
    assert rows[0]["display_value"] == 40 and rows[1]["value"] == 3.25
    assert rows[1]["game_ids"][-1] == "002"
    assert pilot("/agent", body).json() == report
    assert len(pilot().json()["workspaces"]) == 1
    assert pilot(uid="bob").json()["workspaces"] == []
    for suffix, payload, method in [
        ("", None, "GET"),
        ("/fork", dict(title="copy"), "POST"),
        ("", dict(title="rename"), "PATCH"),
        ("/propose", {}, "POST"),
        ("/reproduce", {}, "POST"),
        ("", None, "DELETE"),
    ]:
        assert pilot(wid + suffix, payload, "bob", method).status_code == 404
    assert pilot(wid, cookie="alice-new").status_code == 404
    assert pilot(wid + "/reproduce", {}).json()["status"] == "matched"
    assert pilot(wid + "/propose", {}).json()["status"] == "private_review"
    child = pilot(wid + "/fork", dict(title="copy")).json()["id"]
    assert child != report["id"]
    new = pilot("/grants", {**task("request-02"), "workspace": report["id"]}).json()
    assert pilot("/agent", dict(grant=new["grant"])).json()["run"]["changed"] is False
    assert pilot(wid, dict(title="renamed"), method="PATCH").status_code == 200
    assert pilot(wid).json()["title"] == "renamed"
    assert pilot("/cancel", body).status_code == 200
    assert pilot("/agent", body).status_code == 404
    assert pilot(wid, method="DELETE").status_code == 200
    assert pilot(wid).status_code == 404
    assert not ws.store.queue
    monkeypatch.delenv("NBA_WORKSPACE_SHA256")
    assert pilot("/" + child).status_code == 409
    assert pilot("/" + child + "/fork", dict(title="copy")).status_code == 409


def test_expiry_and_drafts(pilot, monkeypatch):
    bad = task()
    bad["plan"]["draft"]["name"] = "ast_to"
    assert pilot("/grants", bad).status_code == 422
    assert pilot("/grants", {**task(), "sql": "drop"}).status_code == 422
    t = pilot("/grants", task()).json()
    assert pilot("/agent", dict(grant=t["grant"])).status_code == 200
    now = time.time()
    ws.store.clock = lambda: now + 601
    assert pilot("/agent", dict(grant=t["grant"])).status_code == 404
    ws.store.clock = lambda: now + 86401
    assert pilot("/" + t["workspace"]).status_code == 410
    assert "artifact" not in ws.store.spaces[t["workspace"]]["runs"][0]
    assert pilot().json()["workspaces"][0]["plan"]
    ws.store.clock = lambda: now + 31 * 86400
    ws.cleanup()
    assert not ws.store.spaces
    monkeypatch.delenv("NBA_WORKSPACES")
    assert pilot().status_code == 404


def test_cancel_inflight_and_budget(pilot, monkeypatch):
    tickets = [pilot("/grants", task(f"request-{i}")).json() for i in range(3)]
    started = [Event(), Event()]
    finish = Event()
    original = ws.calculate

    def delayed(raw, plan):
        started[int(started[0].is_set())].set()
        assert finish.wait(15)
        return original(raw, plan)

    monkeypatch.setattr(ws, "calculate", delayed)

    def call(i):
        return pilot("/agent", dict(grant=tickets[i]["grant"]))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = []
        try:
            for i in range(2):
                futures.append(pool.submit(call, i))
                assert started[i].wait(5)
            assert call(2).status_code == 429
            assert pilot("/cancel", dict(grant=tickets[0]["grant"])).status_code == 200
        finally:
            finish.set()
        assert [f.result().status_code for f in futures] == [404, 200]
    assert len(pilot().json()["workspaces"]) == 1


def test_limits_and_withdrawal(pilot, monkeypatch):
    first = pilot("/grants", task()).json()
    original = ws.calculate

    def withdraw(*args):
        result = original(*args)
        monkeypatch.delenv("NBA_WORKSPACE_WRITES")
        return result

    monkeypatch.setattr(ws, "calculate", withdraw)
    assert pilot("/agent", {"grant": first["grant"]}).status_code == 403
    assert not ws.store.spaces and not ws.store.running
    assert pilot("/grants", task("request-2")).status_code == 403
    monkeypatch.setenv("NBA_WORKSPACE_WRITES", "1")
    monkeypatch.setattr(ws, "calculate", original)
    for key in ws.store.spent:
        ws.store.spent[key] = 2_000_000_000
    second = pilot("/grants", task("request-2")).json()
    assert pilot("/agent", {"grant": second["grant"]}).status_code == 429


def test_failed_retry_does_not_report_in_progress(pilot, monkeypatch):
    from fastapi import HTTPException

    ticket = pilot("/grants", task()).json()

    def outage(_):
        raise HTTPException(503, "Temporary outage")

    original = ws.Principal.recheck
    monkeypatch.setattr(ws.Principal, "recheck", outage)
    key = {"grant": ticket["grant"]}
    failure = pilot("/agent", key)
    assert (
        failure.status_code == 503 and failure.headers["X-Workspace-Task"] == "failed"
    )
    assert pilot("/grants", task()).status_code == 409
    failed = pilot("/agent", key)
    assert failed.status_code == 409 and "failed" in failed.json()["detail"]
    assert not ws.store.running and not ws.store.spaces
    monkeypatch.setattr(ws.Principal, "recheck", original)
    new = pilot("/grants", task("request-02")).json()
    assert pilot("/agent", {"grant": new["grant"]}).status_code == 200
    assert len(ws.store.spaces) == 1


def test_cookie_rotation_does_not_reset_account_quota(pilot):
    for i in range(20):
        assert (
            pilot("/grants", task(f"cookie-{i:03}"), cookie=f"alice-{i}").status_code
            == 200
        )
    assert pilot("/grants", task("request-21"), cookie="alice-new").status_code == 429
    assert pilot("/grants", task("request-21"), uid="bob").status_code == 200


def test_snapshot_replaced_during_session_check(pilot, monkeypatch):
    import os
    from pathlib import Path

    def replace_source(_):
        Path(os.environ["NBA_WORKSPACE_SNAPSHOT"]).write_text("{}")

    ticket = pilot("/grants", task()).json()
    monkeypatch.setattr(ws.Principal, "recheck", replace_source)
    assert pilot("/agent", {"grant": ticket["grant"]}).status_code == 409
    assert not ws.store.spaces


@pytest.mark.parametrize(
    "name,value",
    [("WEB_CONCURRENCY", "2"), ("WEB_CONCURRENCY", "many"), ("K_SERVICE", "web")],
)
def test_pilot_refuses_multi_process_deployments(pilot, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    assert ws.shared_deployment_reason()
    assert not ws.enabled()
    assert pilot("/grants", task()).status_code == 404
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    monkeypatch.delenv("K_SERVICE", raising=False)
    assert ws.enabled()
    assert pilot("/grants", task()).status_code == 200


def test_source_is_hashed_and_parsed_once_per_file_version(pilot, monkeypatch):
    import os
    from pathlib import Path

    parses = []
    original = ws.snapshot_evidence
    monkeypatch.setattr(
        ws, "snapshot_evidence", lambda data: parses.append(1) or original(data)
    )
    ws._verified_source.cache_clear()
    for key in ("request-01", "request-02"):
        ticket = pilot("/grants", task(key)).json()
        result = pilot("/agent", {"grant": ticket["grant"]})
        assert result.status_code == 200
        size = Path(os.environ["NBA_WORKSPACE_SNAPSHOT"]).stat().st_size
        assert result.json()["run"]["bytes_read"] == (
            size if key == "request-01" else 0
        )
    wid = pilot().json()["workspaces"][0]["id"]
    assert pilot(f"/{wid}/reproduce", {}).json()["status"] == "matched"
    assert len(parses) == 1

    # Approval and expiry are rechecked on every cache hit.
    monkeypatch.setenv("NBA_WORKSPACE_UNTIL", "2000-01-01T00:00:00Z")
    assert pilot(f"/{wid}").status_code == 409
    monkeypatch.setenv("NBA_WORKSPACE_UNTIL", "2099-01-01T00:00:00Z")
    assert pilot(f"/{wid}").status_code == 200

    # A replaced file is hashed again and rejected against the approved digest.
    path = Path(os.environ["NBA_WORKSPACE_SNAPSHOT"])
    replacement = path.with_name("replacement.json")
    replacement.write_bytes(path.read_bytes().replace(b"Example", b"Exampla"))
    replacement.replace(path)
    assert pilot(f"/{wid}").status_code == 409
    assert len(parses) == 1


def test_pilot_refuses_spawned_uvicorn_workers(pilot, monkeypatch):
    # Uvicorn's explicit --workers flag need not set WEB_CONCURRENCY.
    monkeypatch.setattr(ws, "parent_process", lambda: object(), raising=False)
    assert not ws.enabled()
    assert pilot("/grants", task()).status_code == 404


def test_overlapping_first_runs_verify_once(pilot, monkeypatch):
    import os
    from pathlib import Path

    ws._verified_source.cache_clear()
    entered, overlap = Event(), Event()
    parses = []
    original = ws.snapshot_evidence

    def parse(data):
        parses.append(data["sha256"])
        if len(parses) == 1:
            entered.set()
            overlap.wait(timeout=1)
        else:
            overlap.set()
        return original(data)

    monkeypatch.setattr(ws, "snapshot_evidence", parse)
    grants = [pilot("/grants", task(f"request-0{i}")).json()["grant"] for i in (1, 2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(pilot, "/agent", {"grant": grants[0]})
        assert entered.wait(timeout=5)
        b = pool.submit(pilot, "/agent", {"grant": grants[1]})
        responses = [a.result(), b.result()]
    assert [r.status_code for r in responses] == [200, 200]
    assert len(parses) == 1
    size = Path(os.environ["NBA_WORKSPACE_SNAPSHOT"]).stat().st_size
    assert sorted(r.json()["run"]["bytes_read"] for r in responses) == [0, size]


def test_approval_withdrawn_during_parse(pilot, monkeypatch):
    ws._verified_source.cache_clear()
    original = ws.snapshot_evidence

    def withdraw(data):
        monkeypatch.delenv("NBA_WORKSPACE_SHA256")
        return original(data)

    monkeypatch.setattr(ws, "snapshot_evidence", withdraw)
    with pytest.raises(ws.HTTPException) as error:
        ws.read_source()
    assert error.value.status_code == 409
