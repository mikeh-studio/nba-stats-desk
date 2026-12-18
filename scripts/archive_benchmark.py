"""Fixed read-only BigQuery workload. Preview by default, never accepts SQL input."""

import argparse
import hashlib
import json
import math
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from scripts import archive_review
from scripts.archive_analytics import validate_project
from scripts.warehouse_readiness import (
    SQL,
    Benchmark,
    ReviewPolicy,
    Sample,
    assess_performance,
    ids,
    parse,
)

SUMMARY = (
    ("pts", "average"),
    ("ast", "average"),
    ("reb", "average"),
    ("pts", "total"),
    ("ast", "total"),
    ("fg_pct", "ratio"),
    ("fg3_pct", "ratio"),
    ("min", "average"),
    ("ast_to", "ratio"),
    ("three_point_attempt_rate", "ratio"),
)


def workload(project, player):
    validate_project(project)
    if type(player) is not int or not 0 < player < 2**63:
        raise ValueError("invalid player")
    root = project + ".nba_analytics"

    def metric(key, op, season="2025-26", phase="Regular Season"):
        return (
            f"SELECT status,value,release_id FROM `{root}.player_metric`"
            f"('{key}','{op}',{player},'{season}','{phase}',NULL,NULL)"
        )

    cases = {f"summary-{n:02}": metric(*pair) for n, pair in enumerate(SUMMARY, 1)}
    for n, restriction in enumerate(
        (
            "AND lower(home_away)='home'",
            "AND lower(home_away)='away'",
            "AND extract(month from game_date)=10",
            "ORDER BY game_date DESC,game_id DESC LIMIT 10",
        ),
        1,
    ):
        cases[f"split-{n:02}"] = f"""SELECT CASE WHEN COUNT(pts)=0 THEN 'unavailable'
            WHEN COUNT(pts)<COUNT(*) THEN 'partial' ELSE 'ok' END status,
            AVG(pts) AS value, MIN(release_id) release_id FROM (
            SELECT pts,release_id,game_date,game_id FROM `{root}.fct_player_game`
            WHERE season='2025-26' AND season_type='Regular Season' AND player_id={player} {restriction})"""
    for n, key in enumerate(("pts", "ast", "reb"), 1):
        cases[
            f"compare-{n:02}"
        ] = f"""SELECT IF(a.status='ok' AND b.status='ok','ok','unavailable') status,
        a.value-b.value AS value, CONCAT(a.release_id,'/',b.release_id) release_id
        FROM ({metric(key, "average")}) a CROSS JOIN ({metric(key, "average", "2024-25")}) b"""
    cases.update(
        {
            "unavailable-01": metric("pts", "average", "2030-31"),
            "unavailable-02": metric("unknown", "total"),
            "unavailable-03": metric("pts", "average", phase="Playoffs"),
        }
    )
    return cases


def specification(policy, config):
    if (
        set(policy.byte_budgets) != ids(SQL)
        or set(config["expected"]) != ids(SQL)
        or config["baseline"] == config["candidate"]
        or not config["candidate"].endswith("-sandbox")
        or not config["negative_fixture"].strip()
        or any(b <= 0 for b in policy.byte_budgets.values())
    ):
        raise ValueError("incomplete or unsafe benchmark policy")
    for case, expected in config["expected"].items():
        value = expected["value"]
        unavailable = case.startswith("unavailable")
        if (
            expected["status"] != ("unavailable" if unavailable else "ok")
            or (unavailable and value is not None)
            or (
                not unavailable
                and (type(value) not in (int, float) or not math.isfinite(value))
            )
            or (
                case in {"unavailable-01", "unavailable-03"}
                and expected["release_id"] is not None
            )
            or (
                case not in {"unavailable-01", "unavailable-03"}
                and not expected["release_id"]
            )
        ):
            raise ValueError("invalid independent expectation")
    queries = {
        k: workload(config[k], config["player"]) for k in ("baseline", "candidate")
    }
    raw = json.dumps(
        [policy.model_dump(), config, queries], sort_keys=True, allow_nan=False
    )
    return queries, hashlib.sha256(raw.encode()).hexdigest()


def verify_identity(client, analyst):
    """Check the active identity without touching any archive data."""
    from google.cloud import bigquery

    job = client.query(
        "SELECT SESSION_USER() AS analyst",
        location="US",
        job_config=bigquery.QueryJobConfig(
            use_query_cache=False,
            maximum_bytes_billed=1,
            labels={"purpose": "archive_identity"},
        ),
    )
    rows = list(job.result(timeout=30, max_results=2))
    if (
        len(rows) != 1
        or rows[0]["analyst"] != analyst
        or job.user_email != analyst
        or job.total_bytes_billed != 0
    ):
        raise ValueError("unexpected analyst identity or preflight billing")


def sample(client, sql, cap, expected, analyst):
    from google.cloud import bigquery

    cfg = bigquery.QueryJobConfig(
        use_query_cache=False,
        maximum_bytes_billed=cap,
        labels={"purpose": "archive_benchmark"},
    )
    start = time.monotonic()
    job = client.query(sql, job_config=cfg, location="US")
    rows = list(job.result(timeout=120, max_results=2))
    elapsed = (time.monotonic() - start) * 1000
    if len(rows) != 1 or job.cache_hit is not False or job.total_bytes_billed is None:
        raise ValueError("unexpected result count, cache or billing metadata")
    if job.user_email != analyst:
        raise ValueError("unexpected analyst identity")
    row = rows[0]
    actual = row["value"]
    target = expected["value"]
    if (
        row["status"] != expected["status"]
        or row["release_id"] != expected["release_id"]
        or ((actual is None) != (target is None))
        or (
            actual is not None
            and not math.isclose(actual, target, rel_tol=1e-9, abs_tol=1e-9)
        )
    ):
        raise ValueError("analyst answer differs from frozen expectation")
    return dict(
        ms=elapsed, cache_hit=False, billed_bytes=job.total_bytes_billed, failed=False
    ), job.job_id


def utc_now():
    return datetime.now(timezone.utc)


def run(client, policy, config, approved, record, *, access_path, clock=utc_now):
    queries, digest = specification(policy, config)
    if approved != digest or client.project != config["candidate"]:
        raise ValueError("unapproved workload or billing project")
    review_freeze(config, policy)
    freeze = config["freeze"]
    access = archive_review.pinned(access_path, freeze["access_sha256"])
    archive_review.access(config, access, clock())
    analyst = freeze["analyst"]
    verify_identity(client, analyst)
    jobs = set()
    run_id = uuid.uuid4().hex
    performance = {}
    for case in sorted(ids(SQL)):
        results = performance[case] = {"baseline": [], "candidate": []}
        for trial in range(30):
            for lane in (
                ("candidate", "baseline") if trial % 2 else ("baseline", "candidate")
            ):
                cap = policy.byte_budgets[case] - sum(
                    r["billed_bytes"] for r in results[lane]
                )
                if cap <= 0:
                    raise ValueError("aggregate case budget exhausted")
                sql = queries[lane][case]
                start = dict(
                    run_id=run_id,
                    digest=digest,
                    case=case,
                    lane=lane,
                    trial=trial,
                    query_sha256=hashlib.sha256(sql.encode()).hexdigest(),
                )
                try:
                    started = clock()
                    archive_review.access(config, access, started)
                    data, job_id = sample(
                        client, sql, cap, config["expected"][case], analyst
                    )
                    ended = clock()
                    archive_review.access(config, access, ended)
                    if ended < started or not job_id or job_id in jobs:
                        raise ValueError("invalid trial clock or reused job")
                    jobs.add(job_id)
                    start.update(
                        started=started.isoformat(),
                        ended=ended.isoformat(),
                        analyst=analyst,
                    )
                    if not 0 <= data["billed_bytes"] <= cap:
                        raise ValueError("aggregate case budget exceeded")
                except Exception as exc:
                    record(dict(**start, failed=True, error_type=type(exc).__name__))
                    raise
                record(dict(**start, job_id=job_id, **data))
                results[lane].append(data)
    return dict(
        release=policy.release,
        test_version=policy.test_version,
        analyst=dict(run_id=run_id, cases=dict.fromkeys(ids(SQL), True)),
        performance=performance,
    )


def review_freeze(config, policy):
    freeze = config["freeze"]
    if (
        not freeze["analyst"].strip()
        or not freeze["reviewer"].strip()
        or freeze["analyst"].strip().casefold() == freeze["reviewer"].strip().casefold()
        or not freeze["approval_reference"].strip()
        or type(freeze["max_billed_bytes"]) is not int
        or freeze["max_billed_bytes"] < 2 * sum(policy.byte_budgets.values())
        or not all(
            re.fullmatch("[a-f0-9]{64}", freeze[key])
            for key in (
                "games_sha256",
                "teams_sha256",
                "releases_sha256",
                "negative_sha256",
                "access_sha256",
            )
        )
        or freeze["games_sha256"] == freeze["teams_sha256"]
    ):
        raise ValueError("incomplete freeze or insufficient total authorization")


def audit(policy, config, approved, records, *, access_path):
    """Reconstruct results from the original ordered job log, without querying."""
    queries, digest = specification(policy, config)
    review_freeze(config, policy)
    if digest != approved:
        raise ValueError("unapproved log")
    access = archive_review.pinned(access_path, config["freeze"]["access_sha256"])
    now = utc_now()
    archive_review.access(config, access, now)
    previous = datetime.fromisoformat(access["checked_at"])
    records = iter(records)
    jobs = set()
    run_id = None
    performance = {}
    for case in sorted(ids(SQL)):
        samples = {"baseline": [], "candidate": []}
        for trial in range(30):
            for lane in (
                ("candidate", "baseline") if trial % 2 else ("baseline", "candidate")
            ):
                row = next(records, None)
                if not row or row.get("failed") is not False:
                    raise ValueError("failed or incomplete run")
                if run_id is None:
                    run_id = row["run_id"]
                job = row["job_id"]
                started = datetime.fromisoformat(row["started"])
                ended = datetime.fromisoformat(row["ended"])
                if (
                    row["analyst"] != config["freeze"]["analyst"]
                    or started.tzinfo is None
                    or ended.tzinfo is None
                    or not previous <= started <= ended <= now
                ):
                    raise ValueError("unverified analyst or trial time")
                previous = ended
                if (
                    not re.fullmatch("[a-f0-9]{32}", run_id)
                    or row["run_id"] != run_id
                    or not re.fullmatch("[a-zA-Z0-9_-]+", job)
                    or job in jobs
                    or row["digest"] != approved
                    or row["case"] != case
                    or row["lane"] != lane
                    or type(row["trial"]) is not int
                    or row["trial"] != trial
                    or row["query_sha256"]
                    != hashlib.sha256(queries[lane][case].encode()).hexdigest()
                ):
                    raise ValueError("ambiguous or inconsistent trial")
                jobs.add(job)
                samples[lane].append(
                    Sample.model_validate({k: row[k] for k in Sample.model_fields})
                )
        performance[case] = Benchmark(**samples)
    if list(records):
        raise ValueError("extra trials")
    failures = []

    def need(key, ok):
        if not ok:
            failures.append(key)

    stats = assess_performance(performance, policy.byte_budgets, need)
    return dict(
        status="hold" if failures else "ready_for_review",
        blockers=failures,
        run_id=run_id,
        sha256=digest,
        jobs=len(jobs),
        performance=stats,
        billed_bytes=sum(
            sample.billed_bytes
            for pair in performance.values()
            for sample in pair.baseline + pair.candidate
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", type=Path)
    parser.add_argument("config", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--run", metavar="FROZEN_DIGEST")
    action.add_argument("--audit", metavar="FROZEN_DIGEST")
    parser.add_argument("--log-sha256")
    parser.add_argument("--access", type=Path)
    parser.add_argument("--proof", type=Path)
    parser.add_argument("--proof-sha256")
    parser.add_argument("--log", type=Path)
    args = parser.parse_args()
    policy = parse(args.policy.read_text(), ReviewPolicy)
    config = json.loads(args.config.read_text())
    queries, digest = specification(policy, config)
    if (args.audit is not None or args.run is not None) and not args.access:
        parser.error("provide signed access evidence")
    if args.audit is not None:
        if not args.log or not args.log_sha256:
            parser.error("an independently pinned log is required")
        raw = args.log.read_bytes()
        if hashlib.sha256(raw).hexdigest() != args.log_sha256:
            parser.error("log digest mismatch")
        report = audit(
            policy,
            config,
            args.audit,
            (json.loads(line) for line in raw.splitlines()),
            access_path=args.access,
        )
        if not args.proof or not args.proof_sha256:
            parser.error("provide pinned parity and recovery evidence")
        proof = archive_review.pinned(args.proof, args.proof_sha256)
        report["consumer_checks"] = archive_review.parity(
            config, proof, digest, report["run_id"]
        )
        report["restore_seconds"] = archive_review.recovery(
            config, proof["recovery"], datetime.now(timezone.utc)
        )
        print(json.dumps(report, indent=2))
        if report["blockers"]:
            raise SystemExit(1)
        return
    if args.run is None:
        print(json.dumps({"queries": queries, "sha256": digest}, indent=2))
        return
    if not args.log or args.run != digest:
        parser.error("a fresh log and approved digest are required")
    from google.cloud import bigquery

    with args.log.open("x") as log:
        result = run(
            bigquery.Client(project=config["candidate"]),
            policy,
            config,
            args.run,
            lambda row: print(json.dumps(row), file=log, flush=True),
            access_path=args.access,
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
