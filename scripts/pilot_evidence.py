"""Offline final-review gate. No access grants, rollout writes or model calls."""

import argparse
import hashlib
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field
from scripts.ask_eval.fixtures import approval_issue
from scripts.ask_eval.grading import canonical, grade
from scripts.onboarding_review import Digest, Starts, require, work_minutes
from scripts.warehouse_readiness import (
    ASK,
    STOPS,
    Evidence,
    Model,
    Name,
    Planner,
    ReviewPolicy,
    Run,
    evaluate,
    ids,
    parse,
)


class Freeze(Model):
    policy: ReviewPolicy
    matrix: Digest
    source: Digest
    code: Digest
    grader: Digest
    evaluator: Digest
    development: Digest
    starts: Starts
    providers: dict[Name, Literal["openai", "claude", "openrouter"]]
    call_caps: dict[Name, int]
    budget: Digest
    author: Name
    reviewer: Name


class Verdict(Model):
    report: Digest
    planner: Name
    run_id: Name
    # Independent review of displayed values, subject, coverage, dates and scope.
    display: dict[Name, bool]
    unsupported_claims: int = Field(ge=0)


class Day(Model):
    day: date
    stage: Literal["operator", "opt_in"]
    participants: int = Field(gt=0)
    approved: int = Field(gt=0)
    completed: int = Field(gt=0)
    incidents: dict[Name, int]
    receipt: Digest


class Packet(Model):
    freeze: Digest
    evidence: Digest
    operations: Digest
    reviewer: Name
    runs: list[Verdict]
    days: list[Day]


class Activity(Model):
    freeze: Digest
    day: date
    stage: Literal["operator", "opt_in"]
    publication_id: Name
    participants: dict[Digest, bool]
    approvals: dict[Digest, Digest]
    completed: list[Digest]
    incidents: dict[Name, int]
    cleanup_verified: bool
    ask_verified: bool


class Isolation(Model):
    freeze: Digest
    owners: list[Digest]
    workers: list[Digest]
    checks: dict[Name, Digest]


ISOLATION = set(
    "identity encrypted_host tenant_switch session_rotation concurrent_reuse quota_rollover cancellation source_withdrawal cache_invalidation worker_restart backup_deletion crash_reserved crash_artifact reproduction refresh fork revocation expiry readonly quarantine rollback".split()
)


def checked(raw, pin):
    require(hashlib.sha256(raw).hexdigest() == pin, "Evidence digest mismatch")
    return raw


def sequence_of(turns):
    return tuple(" ".join(t["question"].casefold().split()) for t in turns)


def validate_freeze(freeze, document, read):
    roster = freeze.policy.enabled_planners
    models = {k for k, v in roster.items() if v == "model"}
    require(
        freeze.author.casefold() != freeze.reviewer.casefold()
        and list(roster.values()).count("reference") == 1
        and set(freeze.providers) == set(freeze.call_caps) == models
        and all(0 < n <= 500 for n in freeze.call_caps.values()),
        "Invalid planner freeze",
    )
    require(read(freeze.budget).strip(), "Missing approved budget")
    cases = matrix_cases(document, freeze.reviewer)
    corpus = json.loads(read(freeze.development))["cases"]
    baseline = json.loads(
        (
            Path(__file__).resolve().parents[1] / "tests/fixtures/ask/cases.json"
        ).read_bytes()
    )["cases"]
    known = {sequence_of(c["turns"]) for c in corpus + baseline}
    require(
        all(sequence_of(c["turns"]) not in known for c in cases.values()),
        "Development case reused",
    )
    return cases


def matrix_cases(document, reviewer):
    require(
        document["schema_version"] == 2 and document["human_reviewed"] is True,
        "Blind review required",
    )
    cases = {}
    questions = set()
    for case in document["cases"]:
        require(
            case["review"]["status"] == "approved"
            and not approval_issue(case)
            and case["review"]["reviewer"].strip().casefold() == reviewer.casefold(),
            "Unapproved expectation",
        )
        key = case["id"]
        bucket, number = key.rsplit("_", 1)
        require(
            bucket == case["family"]
            and key not in cases
            and not case.get("variant_of"),
            "Duplicate or mislabeled scenario",
        )
        turns = case["turns"]
        require(
            len(turns) >= (2 if bucket == "follow_up" else 1), "Missing conversation"
        )
        sequence = sequence_of(turns)
        require(
            all(sequence) and sequence not in questions, "Duplicate question sequence"
        )
        questions.add(sequence)
        for turn in turns:
            checks = turn["checks"]
            paths = {c["path"]: c["equals"] for c in checks}
            require(
                "status" in paths and len(paths) == len(checks) and len(paths) > 1,
                "Insufficient oracle",
            )
            if bucket == "abstain":
                require(
                    paths["status"]
                    in {
                        "unsupported",
                        "unsupported_coverage",
                        "clarification_required",
                        "empty_cohort",
                        "incomplete_evidence",
                    }
                    and paths.get("tables") == [],
                    "Missing abstention oracle",
                )
            else:
                require(
                    paths["status"] == "ok"
                    and any(
                        p.startswith(
                            ("semantic_evidence.", "tables.", "shot_evidence.")
                        )
                        for p in paths
                    ),
                    "Missing value oracle",
                )
        cases[key] = case
    require(
        {k.rsplit("_", 1)[0] + "-" + k.rsplit("_", 1)[1] for k in cases} == ids(ASK),
        "Incomplete matrix",
    )
    return cases


def adjudicate(freeze, cases, report, verdict):
    kind = freeze.policy.enabled_planners[verdict.planner]
    calls = report["runtime"]["model_calls"]
    require(
        type(calls) is int
        and 0 <= calls <= freeze.call_caps.get(verdict.planner, 0)
        and report["provider"] == freeze.providers.get(verdict.planner, "reference")
        and report["request_count"] == 2 * sum(len(c["turns"]) for c in cases.values())
        and report["grader_sha256"] == freeze.grader
        and report["evaluator_sha256"] == freeze.evaluator,
        "Evaluator or budget mismatch",
    )
    require(
        report["code_sha256"] == freeze.code
        and report["case_sha256"] == freeze.matrix
        and report["source_sha256"] == freeze.source
        and report["harness_passed"] is True,
        "Harness or input mismatch",
    )
    require(report["label"] == verdict.run_id, "Run identifier mismatch")
    usage = report["runtime"]["model_usage"]
    require(
        isinstance(usage, list)
        and len(usage) == calls
        and all(
            type(entry["call"]) is int
            and entry["model"] == verdict.planner
            and entry["provider"] == report["provider"]
            for entry in usage
        )
        and {entry["call"] for entry in usage} == set(range(1, calls + 1)),
        "Incomplete or mismatched model usage",
    )
    if kind == "reference":
        require(
            report["execution_mode"] == "reference_frozen_source_http"
            and report["runtime"]["live"] is False
            and report["model"] == "reference"
            and report["runtime"]["planner"] == "reference"
            and report["runtime"]["model_calls"] == 0,
            "Reference run required",
        )
    else:
        require(
            report["execution_mode"].startswith("live_planner_")
            and report["runtime"]["live"] is True
            and report["model"] == verdict.planner
            and report["runtime"]["planner"].strip().casefold()
            not in {"", "fixture", "reference", "controlled"}
            and any("error_type" not in entry for entry in usage),
            "Live planner mismatch",
        )
    require(
        verdict.unsupported_claims == 0 and set(verdict.display) == ids(ASK),
        "Missing review or unsupported claims",
    )
    require(
        report["cases"] == list(cases.values())
        and len(report["results"]) == len(cases),
        "Wrong corpus",
    )
    outcomes = {}
    for row in report["results"]:
        key = row["id"]
        bucket, number = key.rsplit("_", 1)
        label = bucket + "-" + number
        require(
            label not in outcomes and row["parity"] is True,
            "Duplicate case or transport mismatch",
        )
        passed = verdict.display[label]
        for expected, a, b in zip(
            cases[key]["turns"], row["modes"]["json"], row["modes"]["sse"], strict=True
        ):
            require(
                canonical(a["payload"]) == canonical(b["payload"]),
                "JSON and stream evidence differs",
            )
            for turn in (a, b):
                require(
                    turn["question"] == expected["question"]
                    and turn["http_status"] == 200,
                    "Wrong request or failed endpoint",
                )
                require(
                    type(turn["payload"].get("claim_validation", {}).get("error_count"))
                    is int
                    and turn["payload"]["claim_validation"]["error_count"] == 0,
                    "Unsupported claim",
                )
                checks = grade(turn["payload"], expected["checks"])
                passed = (
                    passed
                    and turn["passed"] is True
                    and all(c["passed"] for c in checks)
                )
        outcomes[label] = passed
    return Run(run_id=verdict.run_id, cases=outcomes)


def operations(packet, evidence, read):
    window = json.loads(read(packet.operations))
    due = {day.isoformat(): met for day, met in evidence.deadlines.items()}
    daily = window["receipts"]
    require(
        window["status"] == "ready_for_review"
        and window["holds"] == []
        and window["missing_watch"] == []
        and window["deadlines"] == due
        and set(daily) == {d for d, met in due.items() if met}
        and window["detection_minutes"] == evidence.detection_minutes
        and window["recovery_minutes"] == evidence.recovery_minutes,
        "Operational window mismatch",
    )
    for receipt in daily.values():
        require(
            receipt["publication_id"]
            and receipt["generation"]
            and read(receipt["sha256"]).strip(),
            "Missing daily proof",
        )
    return daily


def check_pilot(packet, today, read, daily):
    days = packet.days
    expected = [today - timedelta(days=n) for n in range(7, 0, -1)]
    require(
        len(days) == 8
        and days[0].stage == "operator"
        and days[0].day < expected[0]
        and [d.day for d in days[1:]] == expected
        and all(d.stage == "opt_in" for d in days[1:]),
        "Pilot dates or sequence invalid",
    )
    require(len({d.receipt for d in days}) == len(days), "Repeated pilot receipt")
    used = set()
    for d in days:
        require(
            set(d.incidents) == STOPS
            and not any(d.incidents.values())
            and d.completed == d.approved,
            "Incomplete pilot or safety incident",
        )
        activity = parse(read(d.receipt).decode(), Activity)
        require(
            activity.freeze == packet.freeze
            and (activity.day, activity.stage) == (d.day, d.stage)
            and activity.publication_id
            == daily.get(d.day.isoformat(), {}).get("publication_id")
            and activity.incidents == d.incidents
            and activity.ask_verified
            and activity.cleanup_verified
            and len(activity.participants) == d.participants
            and all(activity.participants.values())
            and set(activity.approvals.values()) == set(activity.participants)
            and len(activity.approvals) == d.approved == len(activity.completed)
            and set(activity.completed) == set(activity.approvals)
            and used.isdisjoint(activity.completed),
            "Unmatched pilot activity",
        )
        used.update(activity.completed)
    return expected


def review(freeze, packet, read, today, now=None):
    now = now or datetime.combine(
        today, datetime.min.time(), tzinfo=ZoneInfo("America/New_York")
    )
    require(
        freeze.author.casefold() != freeze.reviewer.casefold()
        and packet.reviewer == freeze.reviewer,
        "Independent reviewer required",
    )
    evidence = parse(read(packet.evidence).decode(), Evidence)
    require(evidence.reviewer == freeze.reviewer, "Reviewer mismatch")
    require(parse(read(packet.freeze).decode(), Freeze) == freeze, "Freeze mismatch")
    require(read(freeze.source).strip(), "Missing evaluation source")
    require(
        freeze.grader
        == hashlib.sha256(
            (Path(__file__).parent / "ask_eval/grading.py").read_bytes()
        ).hexdigest(),
        "Grade with the frozen evaluator",
    )
    cases = validate_freeze(freeze, json.loads(read(freeze.matrix)), read)
    for pin in evidence.proofs.values():
        require(read(pin).strip(), "Empty proof")
    require(evidence.proofs["budget_review"] == freeze.budget, "Cost policy mismatch")
    isolation = parse(read(evidence.proofs["workspace_isolation"]).decode(), Isolation)
    require(
        isolation.freeze == packet.freeze
        and len(set(isolation.owners)) >= 2
        and len(set(isolation.workers)) >= 2
        and set(isolation.checks) == ISOLATION
        and all(read(pin).strip() for pin in isolation.checks.values()),
        "Missing workspace isolation evidence",
    )
    require(
        work_minutes(
            freeze.starts,
            evidence.proofs,
            read,
            freeze.reviewer,
            freeze.policy.release,
            now,
        )
        == evidence.work_minutes,
        "Extension times mismatch",
    )
    daily = operations(packet, evidence, read)
    executions = set()
    planners = {
        k: Planner(kind=v, runs=[]) for k, v in freeze.policy.enabled_planners.items()
    }
    require(
        len({r.report for r in packet.runs}) == len(packet.runs), "Duplicate report"
    )
    for v in packet.runs:
        report = json.loads(read(v.report))
        execution = report["execution_id"]
        require(
            report["pilot_freeze"] == packet.freeze
            and isinstance(execution, str)
            and execution.strip()
            and execution not in executions,
            "Repeated or unbound execution",
        )
        executions.add(execution)
        planners[v.planner].runs.append(adjudicate(freeze, cases, report, v))
    evidence.planners = planners
    evidence.supported_days = check_pilot(packet, today, read, daily)
    return evaluate(evidence, today, freeze.policy)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--freeze", required=True)
    p.add_argument("--packet", required=True)
    args = p.parse_args()

    def read(digest):
        require(
            len(digest) == 64 and all(x in "0123456789abcdef" for x in digest),
            "Invalid file digest",
        )
        return checked((args.directory / digest).read_bytes(), digest)

    try:
        packet = parse(read(args.packet).decode(), Packet)
        require(packet.freeze == args.freeze, "Unrecognized freeze")
        freeze = parse(read(args.freeze).decode(), Freeze)
        now = datetime.now(ZoneInfo("America/New_York"))
        result = review(freeze, packet, read, now.date(), now)
    except (KeyError, ValueError, TypeError, AttributeError, OSError, IndexError):
        p.error("Incomplete or invalid release evidence. Hold rollout.")
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(bool(result["blockers"]))


if __name__ == "__main__":
    raise SystemExit(main())
