"""Offline final-review gate. No access grants, rollout writes or model calls."""

import argparse
import hashlib
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, StringConstraints
from scripts.ask_eval.fixtures import approval_issue
from scripts.ask_eval.grading import canonical, grade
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

Digest = Annotated[str, StringConstraints(pattern="^[a-f0-9]{64}$")]


class Freeze(Model):
    policy: ReviewPolicy
    matrix: Digest
    source: Digest
    code: Digest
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
    reviewer: Name
    runs: list[Verdict]
    days: list[Day]


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def checked(raw, pin):
    require(hashlib.sha256(raw).hexdigest() == pin, "Evidence digest mismatch")
    return raw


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
        sequence = tuple(" ".join(t["question"].casefold().split()) for t in turns)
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
    require(
        report["code_sha256"] == freeze.code
        and report["case_sha256"] == freeze.matrix
        and report["source_sha256"] == freeze.source
        and report["harness_passed"] is True,
        "Harness or input mismatch",
    )
    require(report["label"] == verdict.run_id, "Run identifier mismatch")
    if kind == "reference":
        require(
            report["execution_mode"] == "reference_frozen_source_http"
            and report["runtime"]["planner"] == "reference"
            and report["runtime"]["model_calls"] == 0,
            "Reference run required",
        )
    else:
        require(
            report["execution_mode"].startswith("live_planner_")
            and report["runtime"]["live"] is True
            and report["model"] == verdict.planner
            and report["runtime"]["model_calls"] > 0,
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
                    turn["payload"].get("claim_validation", {}).get("error_count", 0)
                    == 0,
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


def check_pilot(days, today, read):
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
    for d in days:
        require(
            set(d.incidents) == STOPS
            and not any(d.incidents.values())
            and d.completed == d.approved,
            "Incomplete pilot or safety incident",
        )
        require(bool(read(d.receipt).strip()), "Missing pilot receipt")
    return expected


def review(freeze, packet, read, today):
    require(
        freeze.author.casefold() != freeze.reviewer.casefold()
        and packet.reviewer == freeze.reviewer,
        "Independent reviewer required",
    )
    evidence = parse(read(packet.evidence).decode(), Evidence)
    require(evidence.reviewer == freeze.reviewer, "Reviewer mismatch")
    cases = matrix_cases(json.loads(read(freeze.matrix)), freeze.reviewer)
    planners = {
        k: Planner(kind=v, runs=[]) for k, v in freeze.policy.enabled_planners.items()
    }
    require(
        len({r.report for r in packet.runs}) == len(packet.runs), "Duplicate report"
    )
    for v in packet.runs:
        planners[v.planner].runs.append(
            adjudicate(freeze, cases, json.loads(read(v.report)), v)
        )
    evidence.planners = planners
    evidence.supported_days = check_pilot(packet.days, today, read)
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
        result = review(
            freeze, packet, read, datetime.now(ZoneInfo("America/New_York")).date()
        )
    except (KeyError, ValueError, TypeError, AttributeError, OSError, IndexError):
        p.error("Incomplete or invalid release evidence. Hold rollout.")
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(bool(result["blockers"]))


if __name__ == "__main__":
    raise SystemExit(main())
