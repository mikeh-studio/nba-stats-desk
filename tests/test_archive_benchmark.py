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


@pytest.fixture
def recorded(monkeypatch):
    policy, conf = inputs()
    conf["freeze"] = dict(
        analyst="one",
        reviewer="two",
        approval_reference="scope",
        games_sha256="a" * 64,
        teams_sha256="b" * 64,
        releases_sha256="c" * 64,
        negative_sha256="d" * 64,
        access_sha256="e" * 64,
        max_billed_bytes=12000,
    )
    _, digest = bench.specification(policy, conf)
    log = []

    def sample(*args):
        return dict(
            ms=10, billed_bytes=10, failed=False, cache_hit=False
        ), f"job-{len(log)}"

    monkeypatch.setattr(bench, "sample", sample)
    bench.run(
        SimpleNamespace(project=conf["candidate"]), policy, conf, digest, log.append
    )
    return policy, conf, digest, log


def test_rebuild_from_pinned_log(recorded):
    report = bench.audit(*recorded)
    assert report["jobs"] == 1200 and report["billed_bytes"] == 12000
    assert report["status"] == "ready_for_review"
    assert report["performance"]["summary-01"]["baseline"]["p95"] == 10
    policy, conf, _, _ = recorded
    conf["freeze"]["max_billed_bytes"] -= 1
    with pytest.raises(ValueError):
        bench.review_freeze(conf, policy)


@pytest.mark.parametrize(
    "change",
    [
        "order",
        "omitted",
        "extra",
        "query",
        "run",
        "repeat",
        "fail",
        "budget",
        "cache",
        "p95",
        "relative",
    ],
)
def test_reject_benchmark_tampering(recorded, change):
    log = recorded[-1]
    first = log[0]
    if change == "order":
        log[0], log[1] = log[1], log[0]
    if change == "omitted":
        log.pop()
    if change == "extra":
        log.append(first)
    if change == "query":
        first["query_sha256"] = "e" * 64
    if change == "run":
        first["run_id"] = "d" * 32
    if change == "repeat":
        first["job_id"] = log[1]["job_id"]
    if change == "fail":
        first["failed"] = True
    if change == "budget":
        first["billed_bytes"] = 11
    if change == "cache":
        first["cache_hit"] = True
    if change == "p95":
        log[1]["ms"] = log[2]["ms"] = 13
    if change == "relative":
        for row in log[:60]:
            if row["lane"] == "baseline":
                row["billed_bytes"] = 8
    if change in {"budget", "cache", "p95", "relative"}:
        assert bench.audit(*recorded)["status"] == "hold"
    else:
        with pytest.raises(ValueError):
            bench.audit(*recorded)


def test_pinned_archive_review(tmp_path, monkeypatch, capsys, recorded):
    import hashlib
    from datetime import datetime, timedelta, timezone

    from scripts import archive_review as review

    policy, config, _, log = recorded
    freeze = config["freeze"]
    now = datetime.now(timezone.utc)

    def at(seconds):
        return (now + timedelta(seconds=seconds)).isoformat()

    access = dict(
        analyst="one",
        reviewer="two",
        signature_reference="signed",
        checked_at=at(-600),
        expires_at=at(600),
        projects={},
    )
    for project in (config["baseline"], config["candidate"]):
        scope = {
            k: freeze[k]
            for k in (
                "games_sha256",
                "teams_sha256",
                "releases_sha256",
                "negative_sha256",
            )
        }
        scope["checks"] = {
            k: dict(result="allowed", reference=project + k)
            for k in ("summary", "team_view", "metric")
        }
        for k in ("other_workspace", "write", "direct_archive"):
            scope["checks"][k] = dict(
                result="denied",
                target_verified=True,
                reason="accessDenied",
                reference=project + k,
            )
        access["projects"][project] = scope

    def save(name, value):
        raw = value if isinstance(value, str) else json.dumps(value)
        path = tmp_path / name
        path.write_text(raw)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    freeze["access_sha256"] = save("access", access)
    _, digest = bench.specification(policy, config)
    for row in log:
        row["digest"] = digest
    checks = []
    for case, expected in config["expected"].items():
        for channel in ("api", "json", "sse"):
            for cache in ("cold", "warm"):
                checks.append(
                    dict(
                        **expected,
                        player=101,
                        case=case,
                        channel=channel,
                        cache=cache,
                        trace_sha256=hashlib.sha256(
                            str(len(checks)).encode()
                        ).hexdigest(),
                    )
                )
    seasons = {
        name: dict(
            games=1230,
            team_rows=2460,
            player_rows=26500,
            objects_sha256="a" * 64,
            rows_sha256="b" * 64,
            keys_sha256="c" * 64,
            games_sha256="d" * 64,
            scores_sha256="e" * 64,
        )
        for name in ("2023-24", "2024-25", "2025-26")
    }
    restore = dict(
        started=at(-50),
        restored=at(-20),
        cleaned=at(-10),
        project=config["candidate"],
        releases_sha256=freeze["releases_sha256"],
        reviewer="two",
        source="retained",
        copy="isolated",
        signature_reference="signed",
        cleanup_reference="inventory",
        private_verified=True,
        source_unchanged=True,
        before=seasons,
        after=seasons,
    )
    proof = dict(
        checks=checks, recovery=restore, workload_sha256=digest, run_id=log[0]["run_id"]
    )
    save("policy", policy.model_dump_json())
    save("config", config)
    pin = save("log", "\n".join(json.dumps(row) for row in log))
    proof_pin = save("proof", proof)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark",
            str(tmp_path / "policy"),
            str(tmp_path / "config"),
            "--audit",
            digest,
            "--access",
            str(tmp_path / "access"),
            "--log",
            str(tmp_path / "log"),
            "--log-sha256",
            pin,
            "--proof",
            str(tmp_path / "proof"),
            "--proof-sha256",
            proof_pin,
        ],
    )
    bench.main()
    report = json.loads(capsys.readouterr().out)
    assert (
        report["status"] == "ready_for_review"
        and report["consumer_checks"] == 120
        and report["restore_seconds"] == 30
    )
    save("proof", dict(proof, checks=[]))
    with pytest.raises(ValueError, match="digest"):
        bench.main()
    access["projects"][config["candidate"]]["checks"]["direct_archive"]["reason"] = (
        "notFound"
    )
    with pytest.raises(ValueError, match="inconclusive"):
        review.access(config, access, now)
    proof["checks"][-1]["value"] = 0
    with pytest.raises(ValueError, match="answer"):
        review.parity(config, proof, digest, log[0]["run_id"])
    with pytest.raises(ValueError, match="restore"):
        review.recovery(config, dict(restore, after={}), now)
    with pytest.raises(ValueError, match="cleanup"):
        review.recovery(config, dict(restore, copy="retained"), now)
