"""Fixed read-only BigQuery workload. Preview by default, never accepts SQL input."""

import argparse
import hashlib
import json
import math
import time
import uuid
from pathlib import Path

from scripts.archive_analytics import validate_project
from scripts.warehouse_readiness import SQL, ReviewPolicy, ids, parse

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


def sample(client, sql, cap, expected):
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


def run(client, policy, config, approved, record):
    queries, digest = specification(policy, config)
    if approved != digest or client.project != config["candidate"]:
        raise ValueError("unapproved workload or billing project")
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
                    data, job_id = sample(client, sql, cap, config["expected"][case])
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", type=Path)
    parser.add_argument("config", type=Path)
    parser.add_argument("--run", metavar="FROZEN_DIGEST")
    parser.add_argument("--log", type=Path)
    args = parser.parse_args()
    policy = parse(args.policy.read_text(), ReviewPolicy)
    config = json.loads(args.config.read_text())
    queries, digest = specification(policy, config)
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
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
