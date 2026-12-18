"""Recompute independent extension timings from pinned, restricted evidence."""

import json
import math
from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, Field, StringConstraints
from scripts.warehouse_readiness import Model, Name, parse

Digest = Annotated[str, StringConstraints(pattern="^[a-f0-9]{64}$")]
METRICS = ("ast_to", "three_point_attempt_rate")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


class Starts(Model):
    ast_to: Digest
    three_point_attempt_rate: Digest
    adapter: Digest
    ledger: Digest
    manifests: tuple[Digest, Digest]


class Wait(Model):
    start: AwareDatetime
    end: AwareDatetime
    evidence: Digest


class Adapter(Model):
    start: Digest
    finished: AwareDatetime
    external_waits: list[Wait]
    patch: Digest
    tests: Digest
    pair: Digest


class MappingStart(Model):
    started: AwareDatetime
    author: Name
    manifest: Digest


class Trial(Model):
    start: Digest
    attempts: Digest
    minutes: int = Field(gt=0, le=240)
    key: Name
    author: Name
    patch: Digest
    trial: Digest


def verify_metric(read, receipt, key, start, now):
    trial = parse(read(receipt).decode(), Trial)
    clock = json.loads(read(start))
    require(
        trial.start == start
        and trial.key == key == clock["key"]
        and trial.author == clock["author"],
        "Metric start mismatch",
    )
    for pin in (clock["base"], clock["catalog"], trial.patch, trial.trial):
        require(read(pin).strip(), "Missing metric artifact")
    attempts = [json.loads(line) for line in read(trial.attempts).splitlines()]
    last = 0
    for i, row in enumerate(attempts):
        seconds = row["seconds"]
        require(
            type(seconds) in (float, int)
            and last < seconds <= 14400
            and row["passed"] is (i == len(attempts) - 1),
            "Invalid metric attempt",
        )
        last = seconds
    require(
        attempts
        and type(clock["started"]) in (float, int)
        and 0 < clock["started"] <= now.timestamp() - last
        and attempts[-1]["patch"] == trial.patch
        and attempts[-1]["trial"] == trial.trial
        and trial.minutes == math.ceil(last / 60),
        "Missing final parity attempt",
    )
    return trial


def work_minutes(starts, proofs, read, reviewer, release, now: datetime):
    metrics = json.loads(read(proofs["supported_metric_parity"]))
    authors = {"rehearsal", reviewer.casefold()}
    minutes = {}
    for key in METRICS:
        trial = verify_metric(read, metrics[key], key, getattr(starts, key), now)
        require(trial.author.casefold() not in authors, "Independent authors required")
        authors.add(trial.author.casefold())
        minutes[key] = trial.minutes

    mapping = parse(read(starts.adapter).decode(), MappingStart)
    run = parse(read(proofs["adapter_replay"]).decode(), Adapter)
    require(
        mapping.author.casefold() not in {"rehearsal", reviewer.casefold()}
        and run.start == starts.adapter
        and mapping.manifest == starts.manifests[1]
        and run.pair == proofs["authorized_event_season"],
        "Adapter scope mismatch",
    )
    require(
        read(run.patch).strip() and read(run.tests).strip(), "Missing mapping or tests"
    )
    cursor = mapping.started
    elapsed = run.finished - cursor
    seen = set()
    for wait in run.external_waits:
        require(
            cursor <= wait.start < wait.end <= run.finished
            and wait.evidence not in seen
            and read(wait.evidence).strip(),
            "Invalid external wait",
        )
        seen.add(wait.evidence)
        elapsed -= wait.end - wait.start
        cursor = wait.end
    minutes["adapter"] = math.ceil(elapsed.total_seconds() / 60)
    require(
        0 < minutes["adapter"] <= 960 and run.finished <= now, "Invalid mapping time"
    )

    pair = json.loads(read(run.pair))
    feeds = pair["inputs"]
    require(
        pair["schema"] == "shot_pair/1"
        and pair["status"] == "inactive"
        and pair["games"] == 1230
        and pair["ledger"] == starts.ledger
        and pair["release_id"] == release
        and datetime.fromisoformat(pair["expires_at"]) > now
        and tuple(f["manifest"] for f in feeds) == starts.manifests
        and len(set(starts.manifests)) == 2
        and len({f["provider"].strip().casefold() for f in feeds}) == 2
        and {f["mapping"] for f in feeds} == {"remaining-ms/1", "elapsed-ms/1"},
        "Season approval or scope mismatch",
    )
    for feed in feeds:
        receipt = json.loads(read(feed["receipt"]))
        require(
            receipt["holds"] == []
            and receipt["accepted"] == 1230
            and receipt["ledger"] == starts.ledger
            and receipt["mapping_version"] == feed["mapping"]
            and all(receipt[k] == feed[k] for k in ("candidate", "stage", "manifest")),
            "Incomplete season replay",
        )
    return minutes
