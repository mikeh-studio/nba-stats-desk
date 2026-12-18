import json
import sys
from types import SimpleNamespace

import pytest
from scripts import archive_benchmark as bench
from scripts.warehouse_readiness import SQL, ReviewPolicy, ids


def inputs():
    policy = ReviewPolicy(
        release="r",
        test_version="v",
        enabled_planners={"local": "reference"},
        byte_budgets=dict.fromkeys(ids(SQL), 300),
    )
    expected = {
        name: dict(
            value=None if name.startswith("unavailable") else 2,
            status="unavailable" if name.startswith("unavailable") else "ok",
            release_id=None if name in {"unavailable-01", "unavailable-03"} else "r",
        )
        for name in ids(SQL)
    }
    config = dict(
        player=101,
        candidate="analytics-sandbox",
        baseline="baseline-project",
        negative_fixture="withheld playoff scope",
        expected=expected,
    )
    return policy, config


def test_fixed_workload_and_pairing(monkeypatch):
    policy, conf = inputs()
    queries, digest = bench.specification(policy, conf)
    assert set(queries["candidate"]) == ids(SQL)
    assert len(set(queries["candidate"].values())) == 20
    client = SimpleNamespace(project=conf["candidate"])

    def sample(client, sql, cap, expected):
        assert "SELECT" in sql and cap > 0
        return dict(ms=15.0, billed_bytes=10, failed=False, cache_hit=False), "job"

    monkeypatch.setattr(bench, "sample", sample)
    records = []
    result = bench.run(client, policy, conf, digest, records.append)
    assert len(records) == 1200 and [r["lane"] for r in records[:4]] == [
        "baseline",
        "candidate",
        "candidate",
        "baseline",
    ]
    assert all(
        len(side) == 30
        for pair in result["performance"].values()
        for side in pair.values()
    )
    assert all(result["analyst"]["cases"].values())
    conf["player"] = 102
    with pytest.raises(ValueError, match="unapproved"):
        bench.run(client, policy, conf, digest, records.append)


@pytest.mark.parametrize("change", ["unsafe", "missing", "injected", "partial"])
def test_bad_policy(change):
    policy, conf = inputs()
    if change == "unsafe":
        conf["candidate"] = "prod-project"
    if change == "missing":
        conf["expected"].pop("summary-01")
    if change == "injected":
        conf["player"] = "1; DELETE"
    if change == "partial":
        conf["expected"]["summary-01"]["status"] = "partial"
    with pytest.raises(ValueError):
        bench.specification(policy, conf)


@pytest.mark.parametrize(
    "change", ["bytes", "value", "release", "cache", "missing_bill"]
)
def test_failed_trial_is_retained_and_stops(change):
    policy, conf = inputs()
    expected = conf["expected"][sorted(ids(SQL))[0]]
    _, digest = bench.specification(policy, conf)

    def query(sql, job_config, location):
        assert not job_config.use_query_cache and job_config.maximum_bytes_billed == 300
        row = dict(expected)
        if change == "value":
            row["value"] = None
        if change == "release":
            row["release_id"] = "wrong"
        return SimpleNamespace(
            job_id="j",
            cache_hit=change == "cache",
            total_bytes_billed=301
            if change == "bytes"
            else None
            if change == "missing_bill"
            else 1,
            result=lambda **kw: [row],
        )

    records = []
    with pytest.raises(ValueError):
        bench.run(
            SimpleNamespace(project=conf["candidate"], query=query),
            policy,
            conf,
            digest,
            records.append,
        )
    assert len(records) == 1 and records[0]["failed"] is True


def test_execution_requires_nonempty_digest(tmp_path, monkeypatch, capsys):
    policy, config = inputs()
    policy_file = tmp_path / "policy.json"
    config_file = tmp_path / "config.json"
    log = tmp_path / "trials.jsonl"
    policy_file.write_text(policy.model_dump_json())
    config_file.write_text(json.dumps(config))
    argv = ["archive_benchmark", str(policy_file), str(config_file)]
    monkeypatch.setattr(sys, "argv", argv)
    bench.main()
    assert json.loads(capsys.readouterr().out)["sha256"]
    argv.extend(["--run", "", "--log", str(log)])
    with pytest.raises(SystemExit) as error:
        bench.main()
    assert error.value.code == 2
    assert not capsys.readouterr().out
    assert not log.exists()
