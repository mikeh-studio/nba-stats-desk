"""Offline checks of independently captured analyst access, parity and restore evidence."""

import hashlib
import json
import math
import re
from datetime import datetime


def pinned(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("evidence digest mismatch")
    return json.loads(raw)


def access(config, record, now):
    """Reject incomplete permissions tests. No job, grant or write is issued here."""
    freeze = config["freeze"]
    checked = datetime.fromisoformat(record["checked_at"])
    expires = datetime.fromisoformat(record["expires_at"])
    if (
        not checked <= now < expires
        or record["reviewer"] != freeze["reviewer"]
        or record["analyst"] != freeze["analyst"]
        or not record["signature_reference"].strip()
        or set(record["projects"]) != {config["baseline"], config["candidate"]}
    ):
        raise ValueError("stale or mismatched access proof")
    required = {
        "summary": "allowed",
        "team_view": "allowed",
        "metric": "allowed",
        "direct_archive": "denied",
        "other_workspace": "denied",
        "write": "denied",
    }
    receipts = set()
    for scope in record["projects"].values():
        if any(
            scope[k] != freeze[k]
            for k in (
                "games_sha256",
                "teams_sha256",
                "releases_sha256",
                "negative_sha256",
            )
        ) or set(scope["checks"]) != set(required):
            raise ValueError("wrong fixture or incomplete access matrix")
        for name, expected in required.items():
            check = scope["checks"][name]
            receipt = check["reference"].strip()
            if (
                not receipt
                or receipt in receipts
                or check["result"] != expected
                or (
                    expected == "denied"
                    and (
                        check["target_verified"] is not True
                        or check["reason"] != "accessDenied"
                    )
                )
            ):
                raise ValueError("inconclusive access test")
            receipts.add(receipt)


def parity(config, record, digest, run_id):
    if record["workload_sha256"] != digest or record["run_id"] != run_id:
        raise ValueError("parity proof belongs to a different run")
    expected = config["expected"]
    required = {
        (case, channel, cache)
        for case in expected
        for channel in ("api", "json", "sse")
        for cache in ("cold", "warm")
    }
    traces = set()
    for result in record["checks"]:
        key = result["case"], result["channel"], result["cache"]
        trace = result["trace_sha256"]
        if (
            key not in required
            or trace in traces
            or not re.fullmatch("[0-9a-f]{64}", trace)
        ):
            raise ValueError("duplicate or unknown parity result")
        required.remove(key)
        traces.add(trace)
        target = expected[key[0]]
        value = result["value"]
        if (
            result["release_id"] != target["release_id"]
            or result["player"] != config["player"]
            or result["status"] != target["status"]
            or ((value is None) != (target["value"] is None))
            or (
                value is not None
                and (
                    type(value) not in (int, float)
                    or not math.isclose(
                        value, target["value"], abs_tol=1e-9, rel_tol=1e-9
                    )
                )
            )
        ):
            raise ValueError("consumer answer differs from frozen result")
    if required:
        raise ValueError("missing parity results")
    return len(traces)


def recovery(config, record, now):
    started, restored, cleaned = [
        datetime.fromisoformat(record[k]) for k in ("started", "restored", "cleaned")
    ]
    if (
        not started < restored <= cleaned <= now
        or record["project"] != config["candidate"]
        or record["releases_sha256"] != config["freeze"]["releases_sha256"]
        or record["reviewer"] != config["freeze"]["reviewer"]
        or record["source"].strip() == record["copy"].strip()
        or not record["copy"].strip()
        or not record["source"].strip()
        or not record["cleanup_reference"].strip()
        or not record["signature_reference"].strip()
        or record["private_verified"] is not True
        or record["source_unchanged"] is not True
    ):
        raise ValueError("invalid restore or cleanup")
    if (
        set(record["before"]) != {"2023-24", "2024-25", "2025-26"}
        or record["before"] != record["after"]
    ):
        raise ValueError("restore mismatch")
    for item in record["before"].values():
        if (
            item["games"] != 1230
            or item["team_rows"] != 2460
            or type(item["player_rows"]) is not int
            or item["player_rows"] < 2460
            or not all(
                re.fullmatch("[0-9a-f]{64}", item[k])
                for k in (
                    "objects_sha256",
                    "rows_sha256",
                    "keys_sha256",
                    "games_sha256",
                    "scores_sha256",
                )
            )
        ):
            raise ValueError("incomplete recovery evidence")
    return (restored - started).total_seconds()
