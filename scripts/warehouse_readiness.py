"""Offline review of one release evidence bundle. Never authorizes a rollout."""

import argparse
import json
import math
import statistics
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Count = Annotated[int, Field(ge=0)]
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
SQL = {"summary": 10, "split": 4, "compare": 3, "unavailable": 3}
ASK = {"summary": 40, "compare": 20, "rank": 15, "follow_up": 10, "abstain": 15}
WEIGHTS = {
    "integrity": (20, 9),
    "storage": (10, 7),
    "sql": (15, 7),
    "ask": (15, 7),
    "extension": (25, 6),
    "freshness": (15, 4),
}
STOPS = {
    "cross_owner_access",
    "unauthorized_publication",
    "incorrect_ranking",
    "scope_substitution",
    "stale_current",
    "regression",
    "unsupported_claim",
    "budget_violation",
}


class Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Run(Model):
    run_id: Name
    # Fixed matrix IDs. Each Ask verdict covers both JSON and streaming.
    cases: dict[Name, bool]


class Planner(Model):
    kind: Literal["reference", "model"]
    runs: list[Run]


class Sample(Model):
    ms: Positive
    cache_hit: bool
    billed_bytes: Count
    failed: bool


class Benchmark(Model):
    baseline: list[Sample]
    candidate: list[Sample]


class ReviewPolicy(Model):
    """Independently frozen before collecting results."""

    release: Name
    test_version: Name
    enabled_planners: dict[Name, Literal["reference", "model"]] = Field(min_length=1)
    # Total billed bytes allowed across all candidate trials, keyed by SQL case.
    byte_budgets: dict[Name, Count]


class Evidence(Model):
    release: Name
    reviewer: Name
    test_version: Name
    as_of: date
    # References to the independent operator's review records, keyed by check.
    proofs: dict[Name, Name] = Field(default_factory=dict)
    incidents: dict[Name, Count] = Field(default_factory=dict)
    analyst: Run | None = None
    planners: dict[Name, Planner] = Field(default_factory=dict)
    inventory: dict[Name, bool] = Field(default_factory=dict)
    expected_datasets: Annotated[int, Field(gt=0)] | None = None
    # Keys are Eastern deadline dates, with a true result for coverage by noon.
    deadlines: dict[date, bool] = Field(default_factory=dict)
    detection_minutes: Count | None = None
    recovery_minutes: Count | None = None
    work_minutes: dict[Name, Count] = Field(default_factory=dict)
    supported_days: list[date] = Field(default_factory=list)
    performance: dict[Name, Benchmark] = Field(default_factory=dict)


def ids(matrix):
    return {
        f"{group}-{n:02}" for group, size in matrix.items() for n in range(1, size + 1)
    }


def assess_performance(performance, budgets, need):
    stats = {}
    need("cost_suite", set(performance) == ids(SQL))
    for task, bench in performance.items():

        def summarize(samples):
            times = sorted(s.ms for s in samples)
            if not times:
                return {}
            return {
                "median": statistics.median(times),
                "uncached": sum(not s.cache_hit for s in samples),
                "p95": times[math.ceil(0.95 * len(times)) - 1],
                "cache_hits": sum(s.cache_hit for s in samples),
                "failed": sum(s.failed for s in samples),
                "billed_bytes": sum(s.billed_bytes for s in samples),
            }

        a, b = summarize(bench.baseline), summarize(bench.candidate)
        budget = budgets.get(task)
        stats[task] = {"baseline": a, "candidate": b, "byte_budget": budget}
        # Check the approved cap and relative cost independently. No division
        # means a zero-byte baseline cannot hide newly billed scans.
        need(
            f"bytes/{task}",
            bool(a and b)
            and budget is not None
            and a["billed_bytes"] <= budget
            and b["billed_bytes"] <= budget
            and 5 * b["billed_bytes"] <= 6 * a["billed_bytes"],
        )
        need(
            f"perf/{task}",
            len(bench.baseline) == len(bench.candidate) == 30
            and not a["failed"]
            and not b["failed"]
            and a["uncached"] == b["uncached"] > 0
            and Decimal(str(b["p95"])) <= Decimal(str(a["p95"])) * Decimal("1.2"),
        )
    return stats


def evaluate(e: Evidence, today: date, policy: ReviewPolicy | None = None):
    checks = {}

    def need(key, condition):
        checks[key] = bool(condition)

    def proof(*keys):
        for key in keys:
            need(key, key in e.proofs)

    need("current_review", e.as_of == today)
    need("safety", set(e.incidents) == STOPS and not any(e.incidents.values()))
    proof(
        "unique_keys",
        "score_reconciliation",
        "participants",
        "corrections",
        "digest_restore",
        "asset_lineage_and_ttl",
        "single_authority",
        "disposable_cleanup",
        "inventory_reconciled",
        "supported_metric_parity",
        "stable_sql",
        "all_planners_listed",
        "json_stream_parity",
        "workspace_isolation",
        "workspace_cleanup",
        "authorized_event_season",
        "adapter_replay",
        "rollback_signed",
        "operator_pilot",
        "opt_in_pilot",
        "budget_review",
    )
    classified = sum(e.inventory.values())
    need("inventory", classified == len(e.inventory) == e.expected_datasets)
    counts = {}
    seen = set()

    def grade(label, run, matrix, minimum):
        cases = run.cases
        counts[label] = {
            "passed": sum(cases.values()),
            "expected": sum(matrix.values()),
            "run": run.run_id,
            "failed": sorted(k for k in ids(matrix) if not cases.get(k)),
        }
        need(
            label,
            run.run_id not in seen
            and set(cases) == ids(matrix)
            and sum(cases.values()) >= minimum
            and all(v for k, v in cases.items() if k.startswith("abstain-")),
        )
        seen.add(run.run_id)

    need("analyst", e.analyst is not None)
    if e.analyst:
        grade("analyst_suite", e.analyst, SQL, 20)
    need(
        "policy",
        policy is not None
        and (policy.release, policy.test_version) == (e.release, e.test_version),
    )
    need(
        "planners",
        policy is not None
        and policy.enabled_planners == {name: p.kind for name, p in e.planners.items()},
    )
    budgets = policy.byte_budgets if policy else {}
    need("budgets", set(budgets) == ids(SQL))
    for name, planner in e.planners.items():
        need(f"runs/{name}", len(planner.runs) == (3 if planner.kind == "model" else 1))
        for n, run in enumerate(planner.runs, 1):
            grade(f"ask/{name}/{n}", run, ASK, 95)
    for task, limit in (
        ("ast_to", 240),
        ("three_point_attempt_rate", 240),
        ("adapter", 960),
    ):
        need(task, 0 < e.work_minutes.get(task, 0) <= limit)
    dates = [today - timedelta(days=i) for i in range(1, 31)]
    need(
        "freshness", set(e.deadlines) == set(dates) and sum(e.deadlines.values()) >= 29
    )
    need("detection", e.detection_minutes is not None and e.detection_minutes <= 30)
    need("restore", e.recovery_minutes is not None and e.recovery_minutes <= 60)
    need(
        "traffic",
        set(dates[:7]).issubset(e.supported_days)
        and all(day < today for day in e.supported_days),
    )
    stats = assess_performance(e.performance, budgets, need)
    blockers = sorted(k for k, v in checks.items() if not v)
    # A single review bundle moves all dimensions together. Never advertise partial credit.
    ratings = {k: base if blockers else 9 for k, (_, base) in WEIGHTS.items()}
    score = sum(WEIGHTS[k][0] * v for k, v in ratings.items()) / 10
    return {
        "release": e.release,
        "as_of": e.as_of.isoformat(),
        "reviewer": e.reviewer,
        "version": e.test_version,
        "status": "hold" if blockers else "ready_for_review",
        "score": None if any(e.incidents.values()) else score,
        "ratings": None if any(e.incidents.values()) else ratings,
        "blockers": blockers,
        "incidents": e.incidents,
        "cases": counts,
        "classified": [classified, e.expected_datasets],
        "on_time": [sum(e.deadlines.values()), 30],
        "performance": stats,
        "policy": policy.model_dump() if policy else None,
        "proofs": e.proofs,
    }


def parse(text, model=Evidence):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key != key.strip() or key in result:
                raise ValueError("Duplicate or padded key")
            result[key] = value
        return result

    json.loads(text, object_pairs_hook=unique)
    return model.model_validate_json(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=argparse.FileType("r"))
    parser.add_argument("--policy", type=argparse.FileType("r"))
    args = parser.parse_args()
    try:
        evidence = parse(args.bundle.read())
        policy = parse(args.policy.read(), ReviewPolicy) if args.policy else None
    except ValueError:
        parser.error("Invalid private evidence bundle")
    report = evaluate(
        evidence, datetime.now(ZoneInfo("America/New_York")).date(), policy
    )
    print(json.dumps(report, indent=2, allow_nan=False))
    return int(bool(report["blockers"]))


if __name__ == "__main__":
    raise SystemExit(main())
