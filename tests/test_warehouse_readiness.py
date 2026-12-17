import json
from datetime import date, timedelta

import pytest
from pydantic import ValidationError
from scripts.warehouse_readiness import (
    ASK,
    SQL,
    STOPS,
    Evidence,
    ReviewPolicy,
    evaluate,
    ids,
    parse,
)

DAY = date(2026, 6, 30)


def complete():
    sample = {"ms": 100, "cache_hit": False, "billed_bytes": 20, "failed": False}
    days = [(DAY - timedelta(days=i)).isoformat() for i in range(1, 31)]
    return dict(
        release="sealed",
        reviewer="operator",
        test_version="v1",
        as_of=DAY.isoformat(),
        proofs=dict.fromkeys(
            "unique_keys score_reconciliation participants corrections digest_restore asset_lineage_and_ttl single_authority disposable_cleanup inventory_reconciled supported_metric_parity stable_sql all_planners_listed json_stream_parity workspace_isolation workspace_cleanup authorized_event_season adapter_replay rollback_signed operator_pilot opt_in_pilot budget_review".split(),
            "review record",
        ),
        incidents=dict.fromkeys(STOPS, 0),
        analyst=dict(run_id="sql", cases=dict.fromkeys(ids(SQL), True)),
        planners={
            "local": {
                "kind": "model",
                "runs": [
                    dict(run_id=str(n), cases=dict.fromkeys(ids(ASK), True))
                    for n in range(3)
                ],
            }
        },
        inventory={"one": True},
        expected_datasets=1,
        deadlines=dict.fromkeys(days, True),
        detection_minutes=30,
        recovery_minutes=60,
        supported_days=days[:7],
        work_minutes=dict(ast_to=240, three_point_attempt_rate=240, adapter=960),
        performance={
            k: dict(baseline=[sample] * 30, candidate=[sample] * 30) for k in ids(SQL)
        },
    )


def policy():
    return ReviewPolicy(
        release="sealed",
        test_version="v1",
        enabled_planners={"local": "model"},
        byte_budgets=dict.fromkeys(ids(SQL), 1000),
    )


def report(data):
    return evaluate(parse(json.dumps(data)), DAY, policy())


def test_boundaries_and_incident():
    data = complete()
    runs = data["planners"]["local"]["runs"]
    for i in range(1, 6):
        runs[1]["cases"][f"rank-{i:02}"] = False
    data["deadlines"]["2026-06-01"] = False
    result = report(data)
    assert result["score"] == 90 and result["blockers"] == []
    assert result["cases"]["ask/local/2"]["passed"] == 95
    data["incidents"]["cross_owner_access"] = 1
    assert report(data)["score"] is None and report(data)["status"] == "hold"


def test_partial_and_invalid():
    e = Evidence(release="candidate", as_of=DAY, reviewer="operator", test_version="v1")
    assert evaluate(e, DAY)["score"] == 67
    with pytest.raises(ValidationError):
        report(dict(complete(), deadlines={"2026-06-01": "false"}))
    with pytest.raises(ValueError):
        parse('{"release":"first","release":"second"}')


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["planners"]["local"]["runs"][1]["cases"].update(
            {"abstain-01": False}
        ),
        lambda d: d["planners"]["local"]["runs"][1].update(run_id="0"),
        lambda d: d["planners"]["local"]["runs"].pop(),
        lambda d: d["analyst"]["cases"].pop("unavailable-01"),
        lambda d: d["performance"]["summary-01"]["candidate"].pop(),
        lambda d: d["performance"]["split-01"].update(
            candidate=[dict(ms=121, cache_hit=False, billed_bytes=1, failed=False)] * 30
        ),
        lambda d: d["work_minutes"].update(adapter=961),
        lambda d: d["proofs"].pop("authorized_event_season"),
        lambda d: d["incidents"].pop("regression"),
        lambda d: d["deadlines"].update(
            {"2026-05-29": d["deadlines"].pop("2026-06-01")}
        ),
        lambda d: d["supported_days"].pop(),
        lambda d: d.update(as_of="2026-06-29"),
        lambda d: d.update(expected_datasets=2),
        lambda d: d.update(recovery_minutes=61),
    ],
)
def test_incomplete_stays_at_baseline(change):
    data = complete()
    change(data)
    result = report(data)
    assert result["status"] == "hold" and result["score"] == 67 and result["blockers"]


def test_latency_threshold_inclusive():
    data = complete()
    bench = data["performance"]["summary-01"]
    for key, ms in (("baseline", 10.2), ("candidate", 12.24)):
        bench[key] = [dict(bench[key][0], ms=ms)] * 30
    assert report(data)["score"] == 90


def test_independent_policy_controls_enabled_planners():
    e = parse(json.dumps(complete()))
    assert "policy" in evaluate(e, DAY)["blockers"]
    p = policy()
    p.enabled_planners["standalone"] = "reference"
    assert "planners" in evaluate(e, DAY, p)["blockers"]
    e.planners["standalone"] = parse(
        json.dumps(
            {
                "kind": "reference",
                "runs": [{"run_id": "r", "cases": dict.fromkeys(ids(ASK), True)}],
            }
        ),
        type(e.planners["local"]),
    )
    assert evaluate(e, DAY, p)["score"] == 90
    del e.planners["local"]
    assert "planners" in evaluate(e, DAY, p)["blockers"]
    del p.enabled_planners["local"]
    assert evaluate(e, DAY, p)["score"] == 90
    p.enabled_planners["standalone"] = "model"
    assert "planners" in evaluate(e, DAY, p)["blockers"]


def test_policy_is_bound_to_release_and_suite():
    e = parse(json.dumps(complete()))
    p = policy()
    p.release = "older"
    assert "policy" in evaluate(e, DAY, p)["blockers"]
    p = policy()
    p.test_version = "mismatch"
    assert "policy" in evaluate(e, DAY, p)["blockers"]
    p = policy()
    del p.byte_budgets["summary-01"]
    assert "budgets" in evaluate(e, DAY, p)["blockers"]


@pytest.mark.parametrize(
    "before,after,cap,cached,passes",
    [
        (20, 20000, 1000000, False, False),
        (20, 20, 599, False, False),
        (20, 24, 720, False, True),
        (20, 25, 1000, False, False),
        (0, 1, 1000, False, False),
        (0, 0, 0, False, True),
        (0, 0, 0, True, False),
    ],
)
def test_bytes_and_cache_gate(before, after, cap, cached, passes):
    e = parse(json.dumps(complete()))
    p = policy()
    key = "summary-01"
    p.byte_budgets[key] = cap
    for trial in e.performance[key].baseline:
        trial.cache_hit = cached
        trial.billed_bytes = before
    for trial in e.performance[key].candidate:
        trial.cache_hit = cached
        trial.billed_bytes = after
    result = evaluate(e, DAY, p)
    assert (result["status"] == "ready_for_review") == passes
