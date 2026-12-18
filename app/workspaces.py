"""Opt-in workspace pilots for owner-approved runs."""

import hashlib
import hmac
import json
import os
import secrets
import stat
import threading
import time
from collections import deque
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from multiprocessing import parent_process
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app import accounts, workspace_db
from app.agent.semantic_source import snapshot_evidence
from app.agent.semantics import Metric, aggregate, load_contract
from app.seasons import DEFAULT_SEASON, SEASONS

router = APIRouter(prefix="/api/workspaces", route_class=accounts.AccountRoute)
SECRET = secrets.token_bytes(32)
LIMIT = 16 * 1024 * 1024
COUNT_FIELDS = frozenset("pts ast reb stl blk fg3m fg3a fgm fga ftm fta tov".split())


# Hosting platforms that may run several instances, each with its own store.
_SHARED_HOST_MARKERS = ("K_SERVICE", "DYNO")


def shared_deployment_reason():
    """Why this process cannot hold the single in-memory store, or None."""
    # Uvicorn spawns each worker even when --workers is supplied only on
    # the command line. No child can safely own this process-local store.
    if parent_process() is not None:
        return "A spawned worker cannot own the workspace store"
    try:
        workers = int(os.getenv("WEB_CONCURRENCY") or "1")
    except ValueError:
        return "WEB_CONCURRENCY is not a number"
    if workers > 1:
        return f"WEB_CONCURRENCY={workers} starts several workers"
    for marker in _SHARED_HOST_MARKERS:
        if os.getenv(marker):
            return f"{marker} indicates a scaled hosting platform"
    return None


def enabled():
    return workspace_db.configured() or (
        os.getenv("NBA_WORKSPACES") == "local" and not shared_deployment_reason()
    )


def check(ok, status=404, reason="Workspace unavailable"):
    if not ok:
        raise HTTPException(status, reason)


def token():
    return secrets.token_hex(24)


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Draft(Input):
    name: str = Field(pattern="^[a-z][a-z0-9_]{1,39}$")
    numerator: str
    denominator: str

    @model_validator(mode="after")
    def supported(self):
        if (
            self.name in load_contract().metrics
            or self.name == "corner_three_last10"
            or not {self.numerator, self.denominator} <= COUNT_FIELDS
            or self.numerator == self.denominator
        ):
            raise ValueError("Invalid draft ratio")
        return self


class Plan(Input):
    players: list[Annotated[int, Field(gt=0)]] = Field(min_length=1, max_length=5)
    seasons: list[str] = Field(min_length=1, max_length=2)
    phase: Literal["Regular Season", "Playoffs"] = "Regular Season"
    last: int = Field(default=10, ge=1, le=82)
    metric: str = "ast_to"
    draft: Draft | None = None

    @model_validator(mode="after")
    def supported(self):
        if (
            not set(self.seasons) <= set(SEASONS) - {DEFAULT_SEASON}
            or len(set(self.seasons)) != len(self.seasons)
            or len(set(self.players)) != len(self.players)
            or self.metric not in load_contract().metrics
            or (self.draft and len(self.players) * len(self.seasons) > 5)
        ):
            raise ValueError("Unsupported plan")
        return self


class Task(Input):
    key: str = Field(pattern="^[a-zA-Z0-9_-]{8,80}$")
    title: str = Field(min_length=1, max_length=80)
    plan: Plan
    workspace: str | None = None


class Grant(Input):
    grant: str = Field(pattern="^[a-f0-9]{48}$")


class Title(Input):
    title: str = Field(min_length=1, max_length=80)


@dataclass
class Principal:
    owner: str
    cookie: str
    uid: str

    @property
    def quota_id(self):
        return hmac.digest(SECRET, self.uid.encode(), "sha256").hex()

    def recheck(self):
        with accounts._service():
            user = accounts._verify_cookie(self.cookie)
        check(user and user["uid"] == self.uid, 401, "Session expired")
        if workspace_db.configured():
            check(not user.get("_tenant_scoped"))


def principal(request: Request):
    check(enabled())
    uid = accounts._bound_uid(request)
    cookie = request.cookies.get(accounts.SESSION_COOKIE)
    if not cookie:
        raise HTTPException(401, "Sign in required")
    if workspace_db.configured():
        account = accounts._account_user(request)
        check(account is not None and not account.get("_tenant_scoped"))
        return Principal(workspace_db.binding(uid), cookie, uid)
    owner = hmac.digest(SECRET, json.dumps([uid, cookie]).encode(), "sha256").hex()
    return Principal(owner, cookie, uid)


Owner = Annotated[Principal, Depends(principal)]


def approval(expected=None):
    try:
        digest = os.environ["NBA_WORKSPACE_SHA256"]
        until = datetime.fromisoformat(os.environ["NBA_WORKSPACE_UNTIL"])
        check(
            (expected is None or digest == expected)
            and datetime.now(timezone.utc) < until,
            409,
            "Source changed or expired",
        )
        return digest, until.timestamp()
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(409, "Source unavailable") from exc


# Keep I/O separate from the store lock so a slow parse cannot block cancel.
_SOURCE_LOCK = threading.Lock()


class Source(NamedTuple):
    bytes_read: int
    evidence: Any  # None when the approved bytes are not valid evidence


def _identity(info):
    check(
        stat.S_ISREG(info.st_mode) and 0 < info.st_size <= LIMIT,
        409,
        "Source changed or expired",
    )
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@lru_cache(maxsize=1)
def _verified_source(path, digest, identity):
    """Hash and parse one approved file version once.

    Read or digest failures raise and are not cached. Bytes that match the
    approval but are not valid evidence give the same result for that version.
    """
    with path.open("rb") as f:
        check(
            _identity(os.fstat(f.fileno())) == identity,
            409,
            "Source changed or expired",
        )
        raw = f.read(LIMIT + 1)
        check(
            _identity(os.fstat(f.fileno())) == identity,
            409,
            "Source changed or expired",
        )
    check(
        len(raw) == identity[2] and hashlib.sha256(raw).hexdigest() == digest,
        409,
        "Source changed or expired",
    )
    try:
        evidence = snapshot_evidence(json.loads(raw))
    except (ValueError, KeyError, TypeError, OverflowError):
        evidence = None
    return Source(len(raw), evidence)


def read_source(expected=None):
    """Pin exact bytes, independent of the self-reported snapshot checksum.

    The live approval and expiry are checked on every call. The file is hashed
    and parsed again only when its identity (device, inode, size, mtime, ctime)
    or the approved digest changes.
    """
    try:
        # lru_cache alone permits simultaneous misses. Check the current
        # approval after waiting and again after potentially expensive I/O.
        with _SOURCE_LOCK:
            digest, deadline = approval(expected)
            path = Path(os.environ["NBA_WORKSPACE_SNAPSHOT"])
            identity = _identity(path.stat())
            hits = _verified_source.cache_info().hits
            source = _verified_source(path, digest, identity)
            if _verified_source.cache_info().hits != hits:
                source = source._replace(bytes_read=0)
            check(
                path == Path(os.environ["NBA_WORKSPACE_SNAPSHOT"])
                and _identity(path.stat()) == identity,
                409,
                "Source changed or expired",
            )
            _, current_deadline = approval(digest)
            return source, digest, min(deadline, current_deadline)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(409, "Source unavailable") from exc


def calculate(source, plan):
    try:
        check(source.evidence is not None, 409, "Invalid workspace evidence")
        evidence = source.evidence
        contract = load_contract()
        metrics = [contract.metric(plan.metric)]
        if d := plan.draft:
            metrics.append(
                Metric(
                    "draft." + d.name,
                    d.name,
                    d.numerator,
                    d.denominator,
                    None,
                    "rate",
                    "higher",
                    decimals=3,
                    operations=("summary",),
                )
            )
        rows = []
        for season in plan.seasons:
            key = (season, plan.phase)
            check(key in evidence.covered_scopes, 409, "Missing season")
            for pid in plan.players:
                group = sorted(
                    (
                        r
                        for r in evidence.rows
                        if (r["season"], r["season_type"], r["player_id"])
                        == (*key, pid)
                    ),
                    key=lambda r: (r["game_date"], r["game_id"]),
                    reverse=True,
                )[: plan.last]
                check(len(group) == plan.last, 409, "Incomplete appearance window")
                for m in metrics:
                    agg = m.aggregations[0]
                    values = aggregate(group, m, agg)
                    rows.append(
                        dict(
                            player=pid,
                            season=season,
                            through=evidence.data_through[key],
                            metric=m.key,
                            aggregation=agg,
                            **values,
                        )
                    )
        return dict(
            rows=rows,
            snapshot=evidence.snapshot_id,
            contract=contract.version,
            definitions=[m.public() for m in metrics],
            draft=bool(plan.draft),
        )
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        raise HTTPException(409, "Invalid workspace evidence") from exc


class Store:
    def __init__(self):
        self.lock = threading.RLock()
        self.spaces = {}
        self.grants = {}
        self.audit = deque(maxlen=2000)
        self.queue = {}
        self.clock = time.time
        self.running = {}
        self.spent = {}
        self.requests = {}

    def reserve(self, user):
        owner = user.quota_id
        check(
            sum(o == owner for o in self.running.values()) < 2
            and len(self.running) < 8,
            429,
            "Run limit reached",
        )
        key = (owner, int(self.clock() // 86400))
        reserved = self.spent.get(key, 0) + LIMIT
        check(reserved <= 2_000_000_000, 429, "Local computation budget exhausted")
        self.spent[key] = reserved
        slot = token()
        self.running[slot] = owner
        return slot

    @contextmanager
    def reproduction(self, user):
        with self.lock:
            slot = self.reserve(user)
        try:
            yield
        finally:
            with self.lock:
                self.running.pop(slot, None)

    def sweep(self):
        now = self.clock()
        self.requests = {k: v for k, v in self.requests.items() if v > now}
        self.spent = {k: v for k, v in self.spent.items() if k[1] == int(now // 86400)}
        for gid, g in list(self.grants.items()):
            if g["expires"] <= now:
                del self.grants[gid]
        for wid, w in list(self.spaces.items()):
            if w["expires"] <= now:
                del self.spaces[wid]
                continue
            for run in w["runs"]:
                if run["until"] <= now:
                    run.pop("artifact", None)
                    self.queue.pop(run["id"], None)
        valid = {
            r["id"] for w in self.spaces.values() for r in w["runs"] if "artifact" in r
        }
        for rid in set(self.queue) - valid:
            del self.queue[rid]

    def event(self, w, action):
        self.audit.append(dict(workspace=w["id"], at=self.clock(), action=action))

    def space(self, user, wid):
        self.sweep()
        w = self.spaces.get(wid)
        check(w and w["owner"] == user.owner)
        return w

    def grant(self, user, task):
        with self.lock:
            self.sweep()
            check(enabled())
            check(os.getenv("NBA_WORKSPACE_WRITES") == "1", 403, "Writes disabled")
            owned = [g for g in self.grants.values() if g["owner"] == user.owner]
            for g in owned:
                if task.key == g["task"].key:
                    check(task == g["task"], 409, "Retry payload changed")
                    check(g["state"] != "cancelled")
                    check(
                        g["state"] != "failed",
                        409,
                        "Task failed. Submit a new approval to retry.",
                    )
                    return self.ticket(g)
            check(
                sum(g["quota"] == user.quota_id for g in self.grants.values()) < 20
                and len(self.grants) < 500,
                429,
                "Task limit reached",
            )
            if task.workspace:
                self.space(user, task.workspace)
            key = (user.quota_id, user.owner, task.key)
            check(key not in self.requests, 409, "Expired task key")
            check(
                len(self.requests) < 20000
                and sum(k[0] == user.quota_id for k in self.requests) < 500,
                429,
                "Task ledger full",
            )
            source, deadline = approval()
            self.requests[key] = self.clock() + 30 * 86400
            gid = token()
            g = dict(
                id=gid,
                owner=user.owner,
                quota=user.quota_id,
                task=task.model_copy(deep=True),
                source=source,
                expires=min(self.clock() + 600, deadline),
                state="ready",
                workspace=task.workspace or token(),
                run_id=token(),
            )
            self.grants[gid] = g
            return self.ticket(g)

    def ticket(self, g):
        return dict(
            grant=g["id"],
            workspace=g["workspace"],
            expires=g["expires"],
            source=g["source"],
            actions=["run"],
            max_rows=10,
        )

    def active(self, user, gid):
        self.sweep()
        g = self.grants.get(gid)
        check(g and g["owner"] == user.owner and g["state"] != "cancelled")
        return g

    def allocate(self, user, wid, title):
        check(
            len(self.spaces) < 500
            and sum(w["quota"] == user.quota_id for w in self.spaces.values()) < 20,
            429,
            "Workspace limit reached",
        )
        w = dict(
            id=wid,
            owner=user.owner,
            quota=user.quota_id,
            title=title,
            runs=[],
            expires=self.clock() + 30 * 86400,
        )
        self.spaces[wid] = w
        self.event(w, "create")
        return w

    def run(self, user, gid):
        with self.lock:
            g = self.active(user, gid)
            check(os.getenv("NBA_WORKSPACE_WRITES") == "1", 403, "Writes disabled")
            cached = g["state"] == "complete"
            if not cached:
                check(
                    g["state"] != "failed",
                    409,
                    "Task failed. Submit a new approval to retry.",
                )
                check(g["state"] == "ready", 409, "Run already started")
                slot = self.reserve(user)
                g["state"] = "running"
        if cached:
            return self.read(user, g["workspace"], g["run_id"], grant=gid)
        try:
            source, digest, deadline = read_source(g["source"])
            task = g["task"]
            data = calculate(source, task.plan)
            user.recheck()
            verified, _, _ = read_source(digest)
            with self.lock:
                self.active(user, gid)
                check(
                    enabled() and os.getenv("NBA_WORKSPACE_WRITES") == "1",
                    403,
                    "Writes disabled",
                )
                approval(digest)
                check(g["expires"] > self.clock())
                w = (
                    self.space(user, task.workspace)
                    if task.workspace
                    else self.allocate(user, g["workspace"], task.title)
                )
                check(len(w["runs"]) < 10, 429, "Version limit reached")
                previous = w["runs"][-1] if w["runs"] else None
                run = dict(
                    id=g["run_id"],
                    plan=task.plan.model_dump(),
                    source=digest,
                    hash=fingerprint(data),
                    artifact=data,
                    until=min(deadline, self.clock() + 86400),
                    bytes_read=source.bytes_read + verified.bytes_read,
                    changed=None
                    if not previous
                    else previous["source"] != digest
                    or previous["hash"] != fingerprint(data),
                )
                w["runs"].append(run)
                g["state"] = "complete"
                self.event(w, "run")
                return self.view(w, run)
        except Exception as exc:
            with self.lock:
                if g["state"] == "running":
                    g["state"] = "failed"
                    # Only a definitive pre-commit failure can release the
                    # browser's retry key. A lost response keeps the same key.
                    if isinstance(exc, HTTPException):
                        exc.headers = {
                            **(exc.headers or {}),
                            "X-Workspace-Task": "failed",
                        }
                    else:
                        raise HTTPException(
                            503,
                            "Task failed. Submit a new approval to retry.",
                            headers={"X-Workspace-Task": "failed"},
                        ) from exc
            raise
        finally:
            with self.lock:
                self.running.pop(slot, None)

    def read(self, user, wid, rid=None, grant=None):
        with self.lock:
            w = self.space(user, wid)
            runs = [r for r in w["runs"] if not rid or r["id"] == rid]
            check(runs)
            run = runs[-1]
            check("artifact" in run, 410, "Scratch data expired")
        read_source(run["source"])
        with self.lock:
            if grant:
                self.active(user, grant)
            w = self.space(user, wid)
            check(enabled() and (rid or run is w["runs"][-1]), 409, "Workspace changed")
            approval(run["source"])
            check(
                "artifact" in run and self.clock() < run["until"],
                410,
                "Scratch data expired",
            )
            return self.view(w, run)

    def view(self, w, latest):
        return deepcopy(
            dict(
                id=w["id"],
                title=w["title"],
                run=latest,
                versions=[r["id"] for r in w["runs"]],
                events=[e for e in self.audit if e["workspace"] == w["id"]],
            )
        )

    def confirm(self, user, wid, run):
        w = self.space(user, wid)
        check(
            w["runs"][-1]["id"] == run["id"] and self.clock() < run["until"],
            409,
            "Workspace changed",
        )
        approval(run["source"])
        writable()

    def remove(self, user, wid):
        with self.lock:
            w = self.space(user, wid)
            self.event(w, "delete")
            del self.spaces[wid]
            for g in self.grants.values():
                if g["workspace"] == wid:
                    g["state"] = "cancelled"
            self.sweep()


store = Store()


def backend():
    return workspace_db if workspace_db.configured() else store


def writable():
    check(os.getenv("NBA_WORKSPACE_WRITES") == "1", 403, "Writes disabled")


@router.post("/grants")
def delegate(task: Task, user: Owner):
    return backend().grant(user, task)


@router.post("/agent")
def agent_task(task: Grant, user: Owner):
    """Run an approved plan under its owner's session using an expiring retry token."""
    return backend().run(user, task.grant)


@router.post("/cancel")
def cancel(task: Grant, user: Owner):
    if workspace_db.configured():
        return workspace_db.cancel(user, task.grant)
    with store.lock:
        g = store.active(user, task.grant)
        g["state"] = "cancelled"
        return {"status": "cancelled"}


@router.get("")
def listing(user: Owner):
    if workspace_db.configured():
        return workspace_db.listing(user)
    with store.lock:
        store.sweep()
        return {
            "workspaces": [
                dict(
                    id=w["id"],
                    title=w["title"],
                    expires=w["expires"],
                    plan=w["runs"][-1]["plan"],
                    versions=len(w["runs"]),
                )
                for w in store.spaces.values()
                if w["owner"] == user.owner and w["runs"]
            ]
        }


@router.get("/{wid}")
def reopen(wid: str, user: Owner, run_id: str | None = None):
    return backend().read(user, wid, run_id)


@router.patch("/{wid}")
def rename(wid: str, payload: Title, user: Owner):
    if workspace_db.configured():
        return workspace_db.rename(user, wid, payload.title)
    writable()
    with store.lock:
        w = store.space(user, wid)
        w["title"] = payload.title
        store.event(w, "rename")
        return {"id": wid}


@router.delete("/{wid}")
def delete(wid: str, user: Owner):
    backend().remove(user, wid)
    return {"status": "deleted"}


@router.post("/{wid}/fork")
def fork(wid: str, payload: Title, user: Owner):
    if workspace_db.configured():
        return workspace_db.derive(user, wid, payload.title)
    writable()
    run = store.read(user, wid)["run"]
    with store.lock:
        store.confirm(user, wid, run)
        child = store.allocate(user, token(), payload.title)
        child["runs"].append({**run, "parent": run["id"], "id": token()})
        store.event(child, "fork")
        return {"id": child["id"]}


@router.post("/{wid}/reproduce")
def reproduce(wid: str, user: Owner, run_id: str | None = None):
    if workspace_db.configured():
        return workspace_db.reproduce(user, wid, run_id)
    writable()
    frozen = store.read(user, wid, run_id)["run"]
    with store.reproduction(user):
        source, _, _ = read_source(frozen["source"])
        result = calculate(source, Plan.model_validate(frozen["plan"]))
    user.recheck()
    current = store.read(user, wid, run_id)["run"]
    check(
        frozen["id"] == current["id"] and fingerprint(result) == current["hash"],
        409,
        "Reproduction mismatch",
    )
    return {"status": "matched", "hash": current["hash"]}


@router.post("/{wid}/propose")
def propose(wid: str, user: Owner):
    if workspace_db.configured():
        return workspace_db.derive(user, wid)
    writable()
    run = store.read(user, wid)["run"]
    with store.lock:
        store.confirm(user, wid, run)
        check(run["artifact"]["draft"], 409, "Draft required")
        store.queue[run["id"]] = dict(
            workspace=wid,
            owner=user.owner,
            recipe=run["plan"]["draft"],
            evidence=run["hash"],
            status="private_review",
        )
        store.event(store.space(user, wid), "propose")
        return dict(status="private_review", id=run["id"])


def cleanup():
    if workspace_db.configured():
        return workspace_db.cleanup()
    with store.lock:
        store.sweep()
