"""Synthetic gate tests. These fixtures have no operational authority."""

import hashlib
import json
from datetime import timedelta

import pytest
from scripts.ask_eval.fixtures import expectation_digest
from scripts.pilot_evidence import Day, Freeze, Packet, Verdict, checked, review
from scripts.warehouse_readiness import ASK, STOPS, ids
from tests.test_warehouse_readiness import DAY, complete, policy


def sample():
    data = {}

    def save(item):
        raw = json.dumps(item).encode()
        digest = hashlib.sha256(raw).hexdigest()
        data[digest] = raw
        return digest

    items = []
    results = []
    for label in sorted(ids(ASK)):
        family = label.split("-")[0]
        abstain = family == "abstain"
        key = label.replace("-", "_")
        payload = dict(
            status="unsupported" if abstain else "ok", tables=[] if abstain else [label]
        )
        checks = [dict(path="status", equals=payload["status"])]
        checks.append(
            dict(path="tables", equals=[])
            if abstain
            else dict(path="tables.0", equals=label)
        )
        question = "Fixture " + key
        turns = [dict(question=question, checks=checks)] * (
            2 if family == "follow_up" else 1
        )
        case = dict(id=key, family=family, turns=turns)
        case["review"] = dict(
            status="approved",
            reviewer="operator",
            reviewed_at="2026-06-01T00:00:00Z",
            expectation_sha256=expectation_digest(case),
        )
        items.append(case)
        observations = [
            dict(http_status=200, passed=True, question=question, payload=payload)
        ] * len(turns)
        results.append(
            dict(id=key, parity=True, modes=dict(json=observations, sse=observations))
        )
    matrix = save(dict(schema_version=2, human_reviewed=True, cases=items))
    p = policy()
    p.enabled_planners = {"local": "reference", "example": "model"}
    freeze = Freeze(
        policy=p,
        matrix=matrix,
        source="1" * 64,
        code="2" * 64,
        author="builder",
        reviewer="operator",
    )
    runs = []
    for n in range(4):
        run_id = f"run{n}"
        report = dict(
            code_sha256=freeze.code,
            case_sha256=matrix,
            source_sha256=freeze.source,
            cases=items,
            results=results,
            label=run_id,
            harness_passed=True,
            model="example" if n else "reference",
            execution_mode="live_planner_synthetic_http"
            if n
            else "reference_frozen_source_http",
            runtime=dict(
                planner="example" if n else "reference",
                model_calls=int(n > 0),
                live=n > 0,
            ),
        )
        runs.append(
            Verdict(
                report=save(report),
                planner="example" if n else "local",
                run_id=run_id,
                display=dict.fromkeys(ids(ASK), True),
                unsupported_claims=0,
            )
        )
    days = [
        Day(
            day=DAY - timedelta(days=n),
            stage="operator" if n == 8 else "opt_in",
            participants=1,
            approved=2,
            completed=2,
            incidents=dict.fromkeys(STOPS, 0),
            receipt=save(n),
        )
        for n in range(8, 0, -1)
    ]
    packet = Packet(
        freeze=save(freeze.model_dump()),
        evidence=save(complete()),
        reviewer="operator",
        runs=runs,
        days=days,
    )
    return freeze, packet, data


def test_thresholds_each_model_and_reference():
    freeze, packet, data = sample()

    def check():
        return review(freeze, packet, lambda key: checked(data[key], key), DAY)

    assert check()["status"] == "ready_for_review"
    for i in range(1, 6):
        packet.runs[2].display[f"summary-{i:02}"] = False
    assert check()["score"] == 90
    packet.runs[2].display["summary-06"] = False
    assert "ask/example/2" in check()["blockers"]
    packet.runs[0].display["abstain-12"] = False
    assert "ask/local/1" in check()["blockers"]
    packet.runs.pop()
    assert "runs/example" in check()["blockers"]


@pytest.mark.parametrize(
    "defect",
    [
        "self",
        "incident",
        "missing",
        "stale",
        "claim",
        "duplicate",
        "digest",
        "parity",
        "controlled",
        "changed",
        "unreviewed",
    ],
)
def test_hold(defect):
    freeze, packet, data = sample()
    if defect == "self":
        freeze.author = " OPERATOR ".strip()
    if defect == "missing":
        del packet.days[-1].incidents["scope_substitution"]
    if defect == "incident":
        packet.days[2].incidents["cross_owner_access"] = 1
    if defect == "stale":
        packet.days[-1].day = DAY
    if defect == "claim":
        packet.runs[-1].unsupported_claims = 1
    if defect == "duplicate":
        packet.runs[-1] = packet.runs[2]
    if defect == "digest":
        data[packet.evidence] += b" "
    if defect == "unreviewed":
        data[freeze.matrix] = b'{"schema_version":2,"human_reviewed":false}'
    if defect in ("parity", "controlled", "changed"):
        pin = packet.runs[0].report
        report = json.loads(data[pin])
        if defect == "controlled":
            report["execution_mode"] = "controlled_planner_frozen_source_http"
        if defect == "changed":
            report["code_sha256"] = "a" * 64
        if defect == "parity":
            report["results"][0]["modes"]["sse"][0]["payload"]["status"] = "ok"
        data[pin] = json.dumps(report).encode()
    with pytest.raises(ValueError):
        review(
            freeze,
            packet,
            lambda key: checked(data[key], key) if defect == "digest" else data[key],
            DAY,
        )
