"""Optional single-host workspace storage. No network, SQL input or shared filesystem."""

import hashlib
import hmac
import json
import os
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from app import workspaces as ws

LEASE = 90
DAY = 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS spaces(
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL, expires REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ownership ON spaces(owner);
CREATE TABLE IF NOT EXISTS versions(
 seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, wid TEXT NOT NULL REFERENCES spaces ON DELETE CASCADE,
 expires REAL NOT NULL, metadata TEXT NOT NULL, artifact TEXT, proposal TEXT);
CREATE INDEX IF NOT EXISTS history ON versions(wid,seq);
CREATE TABLE IF NOT EXISTS tasks(
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, session TEXT NOT NULL, request_key TEXT NOT NULL,
 signature TEXT NOT NULL, task TEXT, source TEXT NOT NULL, definition TEXT NOT NULL,
 expires REAL NOT NULL, forget REAL NOT NULL, state TEXT NOT NULL, wid TEXT NOT NULL,
 rid TEXT UNIQUE NOT NULL, UNIQUE(owner,request_key));
CREATE TABLE IF NOT EXISTS charges(
 rid TEXT PRIMARY KEY, owner TEXT NOT NULL, day INTEGER NOT NULL, lease REAL NOT NULL, fence TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS budgets ON charges(owner,day);
CREATE TABLE IF NOT EXISTS audit(wid TEXT NOT NULL, action TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS events ON audit(wid);
CREATE TABLE IF NOT EXISTS stops(
 epoch INTEGER PRIMARY KEY, mode TEXT NOT NULL, at REAL NOT NULL, operator TEXT NOT NULL,
 receipt TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS quarantined(
 wid TEXT PRIMARY KEY REFERENCES spaces(id) ON DELETE CASCADE);
"""


def configured():
    return (
        os.getenv("NBA_WORKSPACES") == "sqlite"
        and not any(os.getenv(k) for k in ws._SHARED_HOST_MARKERS)
        and bool(os.getenv("NBA_FIREBASE_PROJECT_ID"))
        and bool(os.getenv("NBA_WORKSPACE_DIR"))
        and len(os.getenv("NBA_WORKSPACE_SECRET", "")) >= 32
    )


def binding(uid, cookie=None):
    ws.check(configured())
    parts = [os.environ["NBA_FIREBASE_PROJECT_ID"], uid, cookie]
    return hmac.digest(
        os.environ["NBA_WORKSPACE_SECRET"].encode(),
        json.dumps(parts).encode(),
        "sha256",
    ).hex()


def directory():
    ws.check(configured())
    home = Path(os.environ["NBA_WORKSPACE_DIR"])
    info = home.lstat()
    ws.check(
        home.is_absolute()
        and stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o077,
        503,
        "Private workspace directory required",
    )
    return home


def control(user, write=False, source=None):
    """One operator-owned file for every process. Never use a cached grant as authority."""
    ws.check(user.owner == binding(user.uid))
    try:
        policy = json.loads((directory() / "access.json").read_bytes())
        members = policy["members"]
        ws.check(
            policy["project"] == os.environ["NBA_FIREBASE_PROJECT_ID"]
            and isinstance(members, list)
            and user.uid in members
        )
        if write:
            ws.writable()
            ws.check(policy["writes"] is True, 403, "Writes disabled")
        if source:
            until = datetime.fromisoformat(policy["until"])
            ws.check(
                source == policy["source"] and datetime.now(timezone.utc) < until,
                409,
                "Source changed or expired",
            )
            return min(until.timestamp(), ws.approval(source)[1])
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(403, "Workspace access unavailable") from exc


def event(db, wid, action):
    db.execute("INSERT INTO audit VALUES (?,?,?)", (wid, action, time.time()))


def purge(db):
    now = time.time()
    for row in db.execute("SELECT id FROM spaces WHERE expires<=?", (now,)):
        event(db, row[0], "expire")
    db.execute("DELETE FROM spaces WHERE expires<=?", (now,))
    for row in db.execute(
        "SELECT wid FROM versions WHERE expires<=? AND artifact IS NOT NULL", (now,)
    ):
        event(db, row[0], "purge")
    db.execute(
        "UPDATE versions SET artifact=NULL, proposal=NULL WHERE expires<=? AND artifact IS NOT NULL",
        (now,),
    )
    db.execute(
        "UPDATE tasks SET task=NULL WHERE expires<=? AND task IS NOT NULL", (now,)
    )
    db.execute("DELETE FROM tasks WHERE forget<=?", (now,))
    # Keep yesterday's reservations until a grant crossing midnight can no
    # longer retry. The daily budget query counts only today's charges.
    db.execute(
        "DELETE FROM charges WHERE day<? AND lease<=?", (int(now // DAY) - 1, now)
    )
    db.execute("DELETE FROM audit WHERE at<?", (now - 30 * DAY,))


@contextmanager
def transaction(user=None, write=False):
    try:
        path = directory() / "workspaces.sqlite3"
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            ws.check(
                stat.S_ISREG(info.st_mode)
                and info.st_uid == os.getuid()
                and not info.st_mode & 0o077,
                503,
            )
        finally:
            os.close(fd)
        with closing(sqlite3.connect(path, timeout=5, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.executescript(
                "PRAGMA foreign_keys=ON; PRAGMA secure_delete=ON; BEGIN IMMEDIATE;"
                + SCHEMA
            )
            if user:
                control(user, write)
                enforce_mode(db, write)
            purge(db)
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            if user:
                control(user, write)
                enforce_mode(db, write)
            yield db
            db.commit()
    except (sqlite3.Error, OSError) as exc:
        raise HTTPException(503, "Workspace storage unavailable") from exc


def pilot_state(db):
    row = db.execute("SELECT * FROM stops ORDER BY epoch DESC LIMIT 1").fetchone()
    return dict(row) if row else dict(epoch=0, mode="open")


def enforce_mode(db, write):
    mode = pilot_state(db)["mode"]
    ws.check(
        mode == "open" or (not write and mode == "readonly"),
        403,
        "Workspace pilot paused",
    )


class Clearance(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    project: str
    epoch: int
    incident: str
    reviewer: str
    resume: bool


def transition(mode, epoch, operator, receipt, clearance=None):
    """Local operator only. The pinned clearance comes from an independent reviewer."""
    ws.check(mode in ("readonly", "quarantine", "open") and operator.strip(), 400)
    ws.check(len(receipt) == 64 and all(c in "0123456789abcdef" for c in receipt), 400)
    with transaction() as db:
        state = pilot_state(db)
        ws.check(
            epoch == state["epoch"] and mode != state["mode"], 409, "Stale transition"
        )
        if mode == "open":
            ws.check(
                clearance is not None
                and hashlib.sha256(clearance).hexdigest() == receipt,
                403,
            )
            decision = Clearance.model_validate_json(clearance)
            reviewer = decision.reviewer.strip().casefold()
            ws.check(
                decision.project == os.environ["NBA_FIREBASE_PROJECT_ID"]
                and decision.epoch == epoch
                and decision.incident == state["receipt"]
                and decision.resume is True
                and reviewer
                and reviewer
                not in {
                    operator.strip().casefold(),
                    state["operator"].strip().casefold(),
                },
                403,
            )
        else:
            ws.check(state["mode"] != "quarantine", 409)
            db.execute("UPDATE tasks SET task=NULL,state='cancelled'")
            if mode == "quarantine":
                db.execute("INSERT OR IGNORE INTO quarantined SELECT id FROM spaces")
        db.execute(
            "INSERT INTO stops VALUES(?,?,?,?,?)",
            (epoch + 1, mode, time.time(), operator.strip(), receipt),
        )
        return pilot_state(db)


def space(db, user, wid):
    row = db.execute(
        "SELECT * FROM spaces WHERE id=? AND owner=? AND expires>? AND id NOT IN (SELECT wid FROM quarantined)",
        (wid, user.owner, time.time()),
    ).fetchone()
    ws.check(row)
    return row


def task_for(db, user, gid):
    g = db.execute(
        "SELECT * FROM tasks WHERE id=? AND owner=? AND session=? AND expires>? AND state!='cancelled'",
        (gid, user.owner, binding(user.uid, user.cookie), time.time()),
    ).fetchone()
    ws.check(g)
    return g


def validate(db, user, g):
    ws.check(
        g["state"] != "failed", 409, "Task failed. Submit a new approval to retry."
    )
    task = ws.Task.model_validate_json(g["task"])
    ws.check(
        ws.fingerprint(task.model_dump()) == g["signature"]
        and definition(task.plan) == g["definition"],
        409,
        "Definition changed",
    )
    if task.workspace:
        space(db, user, task.workspace)
    return task, control(user, True, g["source"])


def definition(plan):
    contract = ws.load_contract()
    return ws.fingerprint(
        [contract.version, contract.metric(plan.metric).public(), plan.model_dump()]
    )


def grant(user, task):
    signature = ws.fingerprint(task.model_dump())
    with transaction(user, True) as db:
        previous = db.execute(
            "SELECT id,expires FROM tasks WHERE owner=? AND request_key=?",
            (user.owner, task.key),
        ).fetchone()
        if previous:
            ws.check(previous["expires"] > time.time(), 409, "Expired task key")
            gid = previous["id"]
        else:
            active, total = db.execute(
                "SELECT count(task),count(*) FROM tasks WHERE owner=?", (user.owner,)
            ).fetchone()
            ws.check(
                active < 20
                and total < 500
                and db.execute("SELECT count(*) FROM tasks").fetchone()[0] < 20000,
                429,
                "Task limit reached",
            )
            digest, _ = ws.approval()
            until = control(user, True, digest)
            gid = ws.token()
            db.execute(
                "INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    gid,
                    user.owner,
                    binding(user.uid, user.cookie),
                    task.key,
                    signature,
                    task.model_dump_json(),
                    digest,
                    definition(task.plan),
                    min(time.time() + 600, until),
                    time.time() + 30 * DAY,
                    "ready",
                    task.workspace or ws.token(),
                    ws.token(),
                ),
            )
        g = task_for(db, user, gid)
        ws.check(g["signature"] == signature, 409, "Retry payload changed")
        validate(db, user, g)
        return dict(
            grant=gid,
            workspace=g["wid"],
            expires=g["expires"],
            source=g["source"],
            actions=["run"],
            max_rows=10,
        )


def reserve(db, user, rid):
    now = time.time()
    existing = db.execute("SELECT lease FROM charges WHERE rid=?", (rid,)).fetchone()
    ws.check(not existing or existing[0] <= now, 409, "Run already started")
    total, owned = db.execute(
        "SELECT count(*),count(CASE WHEN owner=? THEN 1 END) FROM charges WHERE lease>?",
        (user.owner, now),
    ).fetchone()
    ws.check(total < 8 and owned < 2, 429, "Run limit reached")
    fence = ws.token()
    day = int(now // DAY)
    if existing:
        db.execute(
            "UPDATE charges SET lease=?,fence=? WHERE rid=?", (now + LEASE, fence, rid)
        )
    else:
        spent = db.execute(
            "SELECT count(*) FROM charges WHERE owner=? AND day=?", (user.owner, day)
        ).fetchone()[0]
        ws.check(
            (spent + 1) * ws.LIMIT <= 2_000_000_000,
            429,
            "Local computation budget exhausted",
        )
        db.execute(
            "INSERT INTO charges VALUES (?,?,?,?,?)",
            (rid, user.owner, day, now + LEASE, fence),
        )
    return fence


def finish(db, rid, fence):
    return db.execute(
        "UPDATE charges SET lease=0 WHERE rid=? AND fence=? AND lease>?",
        (rid, fence, time.time()),
    ).rowcount


def allocate(db, user, wid, title):
    total, owned = db.execute(
        "SELECT count(*),count(CASE WHEN owner=? THEN 1 END) FROM spaces", (user.owner,)
    ).fetchone()
    ws.check(total < 500 and owned < 20, 429, "Workspace limit reached")
    db.execute(
        "INSERT INTO spaces VALUES(?,?,?,?)",
        (wid, user.owner, title, time.time() + 30 * DAY),
    )
    event(db, wid, "create")


def save(db, wid, run):
    artifact = json.dumps(run["artifact"], allow_nan=False)
    ws.check(
        len(artifact.encode()) <= 256 * 1024 and len(run["artifact"]["rows"]) <= 10,
        429,
        "Artifact limit reached",
    )
    metadata = json.dumps(
        {k: v for k, v in run.items() if k != "artifact"}, allow_nan=False
    )
    db.execute(
        "INSERT INTO versions(id,wid,expires,metadata,artifact) VALUES(?,?,?,?,?)",
        (run["id"], wid, run["until"], metadata, artifact),
    )


def selected(db, user, wid, rid=None):
    space(db, user, wid)
    row = db.execute(
        "SELECT * FROM versions WHERE wid=? AND (? IS NULL OR id=?) ORDER BY seq DESC LIMIT 1",
        (wid, rid, rid),
    ).fetchone()
    ws.check(row)
    ws.check(
        row["artifact"] and time.time() < row["expires"], 410, "Scratch data expired"
    )
    run = json.loads(row["metadata"])
    control(user, source=run["source"])
    artifact = json.loads(row["artifact"])
    ws.check(
        ws.fingerprint(artifact) == run["hash"]
        and ws.fingerprint(run["plan"]) == run["plan_hash"],
        409,
        "Evidence changed",
    )
    return dict(**run, artifact=artifact)


def view(db, user, wid, run):
    w = space(db, user, wid)
    versions = [
        r[0]
        for r in db.execute("SELECT id FROM versions WHERE wid=? ORDER BY seq", (wid,))
    ]
    events = [
        dict(r)
        for r in db.execute(
            "SELECT wid AS workspace,action,at FROM audit WHERE wid=? ORDER BY rowid",
            (wid,),
        )
    ]
    return dict(id=wid, title=w["title"], run=run, versions=versions, events=events)


def read(user, wid, rid=None, grant_id=None):
    with transaction(user) as db:
        frozen = selected(db, user, wid, rid)
    user.recheck()
    ws.read_source(frozen["source"])
    with transaction(user) as db:
        if grant_id:
            task_for(db, user, grant_id)
        current = selected(db, user, wid, rid)
        ws.check(frozen["id"] == current["id"], 409, "Workspace changed")
        return view(db, user, wid, current)


def run(user, gid):
    with transaction(user, True) as db:
        g = task_for(db, user, gid)
        task, deadline = validate(db, user, g)
        wid, rid = g["wid"], g["rid"]
        cached = g["state"] == "complete"
        if not cached:
            fence = reserve(db, user, rid)
            db.execute("UPDATE tasks SET state='running' WHERE id=?", (gid,))
    if cached:
        return read(user, wid, rid, gid)
    try:
        source, digest, until = ws.read_source(g["source"])
        data = ws.calculate(source, task.plan)
        user.recheck()
        verified, _, current_deadline = ws.read_source(digest)
        with transaction(user, True) as db:
            active = task_for(db, user, gid)
            _, current = validate(db, user, active)
            ws.check(
                active["state"] == "running" and finish(db, rid, fence),
                409,
                "Lease lost",
            )
            if not task.workspace:
                allocate(db, user, wid, task.title)
            prior = db.execute(
                "SELECT metadata FROM versions WHERE wid=? ORDER BY seq DESC", (wid,)
            ).fetchall()
            ws.check(len(prior) < 10, 429, "Version limit reached")
            previous = json.loads(prior[0][0]) if prior else None
            result_hash = ws.fingerprint(data)
            plan = task.plan.model_dump()
            result = dict(
                id=rid,
                plan=plan,
                plan_hash=ws.fingerprint(plan),
                definition=g["definition"],
                source=digest,
                release_id=data["snapshot"],
                hash=result_hash,
                artifact=data,
                until=min(
                    until, deadline, current, current_deadline, time.time() + DAY
                ),
                bytes_read=source.bytes_read + verified.bytes_read,
                changed=None
                if not previous
                else previous["source"] != digest or previous["hash"] != result_hash,
            )
            save(db, wid, result)
            event(db, wid, "run")
            db.execute("UPDATE tasks SET state='complete' WHERE id=?", (gid,))
            response = view(db, user, wid, result)
            # One transaction publishes the artifact, run, receipt and budget.
            control(user, True, digest)
            ws.check(
                time.time() < min(active["expires"], result["until"]),
                409,
                "Approval expired",
            )
            return response
    except Exception as error:
        with transaction() as db:
            if finish(db, rid, fence):
                db.execute(
                    "UPDATE tasks SET state='failed' WHERE id=? AND state='running'",
                    (gid,),
                )
                headers = {"X-Workspace-Task": "failed"}
                if isinstance(error, HTTPException):
                    error.headers = headers
                else:
                    raise HTTPException(
                        503,
                        "Task failed. Submit a new approval to retry.",
                        headers=headers,
                    ) from error
        raise


def cancel(user, gid):
    with transaction(user) as db:
        g = task_for(db, user, gid)
        db.execute("UPDATE tasks SET state='cancelled' WHERE id=?", (gid,))
        event(db, g["wid"], "cancel")
    return {"status": "cancelled"}


def listing(user):
    with transaction(user) as db:
        items = []
        for row in db.execute(
            """SELECT s.id,s.title,s.expires,v.metadata,
            (SELECT count(*) FROM versions WHERE wid=s.id) AS versions
            FROM spaces s JOIN versions v ON v.seq=(SELECT max(seq) FROM versions WHERE wid=s.id)
            WHERE s.owner=? AND v.artifact IS NOT NULL AND s.id NOT IN (SELECT wid FROM quarantined) ORDER BY v.seq DESC""",
            (user.owner,),
        ):
            item = dict(row)
            metadata = json.loads(item.pop("metadata"))
            try:
                ws.approval(metadata["source"])
                control(user, source=metadata["source"])
            except HTTPException as error:
                if error.status_code == 409:
                    continue
                raise
            item["plan"] = metadata["plan"]
            items.append(item)
    return {"workspaces": items}


def rename(user, wid, title):
    with transaction(user, True) as db:
        space(db, user, wid)
        db.execute("UPDATE spaces SET title=? WHERE id=?", (title, wid))
        event(db, wid, "rename")
    return {"id": wid}


def remove(user, wid):
    with transaction(user) as db:
        space(db, user, wid)
        db.execute("DELETE FROM spaces WHERE id=?", (wid,))
        db.execute("UPDATE tasks SET state='cancelled',task=NULL WHERE wid=?", (wid,))
        event(db, wid, "delete")


def derive(user, wid, title=None):
    frozen = read(user, wid)["run"]
    with transaction(user, True) as db:
        current = selected(db, user, wid)
        ws.check(current["id"] == frozen["id"], 409, "Workspace changed")
        if title is None:
            ws.check(current["artifact"]["draft"], 409, "Draft required")
            proposal = dict(
                recipe=current["plan"]["draft"],
                evidence=current["hash"],
                status="private_review",
            )
            db.execute(
                "UPDATE versions SET proposal=? WHERE id=?",
                (json.dumps(proposal), current["id"]),
            )
            event(db, wid, "propose")
            return dict(status="private_review", id=current["id"])
        child = ws.token()
        allocate(db, user, child, title)
        save(db, child, {**current, "parent": current["id"], "id": ws.token()})
        event(db, child, "fork")
        return dict(id=child)


def reproduce(user, wid, run_id=None):
    frozen = read(user, wid, run_id)["run"]
    plan = ws.Plan.model_validate(frozen["plan"])
    rid = ws.token()
    with transaction(user, True) as db:
        ws.check(definition(plan) == frozen["definition"], 409, "Definition changed")
        control(user, True, frozen["source"])
        fence = reserve(db, user, rid)
    try:
        source, _, _ = ws.read_source(frozen["source"])
        result = ws.calculate(source, plan)
        current = read(user, wid, run_id)["run"]
        ws.check(
            frozen["id"] == current["id"] and ws.fingerprint(result) == current["hash"],
            409,
            "Reproduction mismatch",
        )
        control(user, True, frozen["source"])
        return {"status": "matched", "hash": current["hash"]}
    finally:
        with transaction() as db:
            finish(db, rid, fence)


def cleanup():
    with transaction():
        pass
