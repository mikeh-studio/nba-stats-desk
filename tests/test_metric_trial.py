import hashlib
import json
import sqlite3

import pytest
import yaml
from app import main
from app.agent.analytics_sql import projection
from app.agent.semantics import CATALOG_PATH, aggregate, load_contract
from fastapi.testclient import TestClient
from scripts.metric_trial import TRIALS, start, verify
from tests.test_reference_intelligence import agent, source


@pytest.mark.parametrize("key", TRIALS)
def test_restoration(tmp_path, key):
    folder = tmp_path / key
    start(folder, key)
    record = json.loads((folder / "start.json").read_text())
    with pytest.raises(ValueError, match="frozen"):
        verify(folder, record)
    trial = folder / "trial.yml"
    spec = yaml.safe_load(CATALOG_PATH.read_text())
    trial.write_text(yaml.safe_dump(spec, sort_keys=False))
    assert verify(folder, record) == verify(folder, record)
    patch = (folder / "trial.diff").read_text()
    assert "ask_serving_metrics.json" in patch and "player_metric.sql" in patch


@pytest.mark.parametrize("key", TRIALS)
def test_consumers(monkeypatch, key):
    ratio = key == "three_point_attempt_rate"
    num, den, alias, x, y, display = (
        ("fg3a", "fga", "3PAr", 4, 11, "36.4%")
        if ratio
        else ("ast", "tov", "AST/TO", 8, 3, "2.667")
    )
    warehouse = source()
    for row in warehouse.rows:
        row.update(ast=8, tov=3, fg3a=4, fga=11, fg3m=1, fgm=4)
    rows = [
        r
        for r in warehouse.rows
        if r["season"] == "2024-25"
        and r["season_type"] == "Regular Season"
        and r["player_id"] == 1
    ]
    assert len(rows) == 7
    rows[-1].update(team_abbr="XYZ", min=52)
    metric = load_contract().metric(key)
    assert metric.operations == ("summary", "compare")
    monkeypatch.setattr(main, "_warehouse_repository", lambda *_: object())
    monkeypatch.setattr(
        main, "load_research_evidence", lambda *_: warehouse.load(["2024-25"])[1]
    )
    client = TestClient(main.app)
    definitions = client.get("/api/analytics/metrics", params={"q": alias}).json()[
        "metrics"
    ]
    assert any(d["key"] == key and d["version"] == 1 for d in definitions)
    scope = dict(player_id=1, season="2024-25")
    request = dict(metric=key, scope=scope)
    assert (
        client.post(
            "/api/analytics/query", json=dict(request, split="team")
        ).status_code
        == 422
    )
    api = client.post(
        "/api/analytics/query", json=dict(request, baseline=dict(scope, player_id=2))
    ).json()
    assert api["difference"] == 0
    asker = agent(warehouse)
    question = f"What was Alex Example's {alias} in the 2024-25 regular season?"
    answer = asker.answer(question)
    assert (
        display in answer["answer"] and answer["claim_validation"]["error_count"] == 0
    )
    ask = answer["semantic_evidence"]["rows"][0]
    assert sorted(ask["game_ids"]) == sorted(r["game_id"] for r in rows)
    assert ask["value"] == pytest.approx(x / y, rel=1e-9, abs=1e-9)
    comparison = asker.answer(
        f"Compare Alex Example and Blair Sample by {alias} in the 2024-25 regular season"
    )
    assert (
        display in comparison["answer"]
        and comparison["claim_validation"]["error_count"] == 0
    )
    assert not asker.answer(f"Top 5 players by {alias} in the 2024-25 regular season")[
        "tables"
    ]
    for follow in comparison["followups"]:
        assert asker.answer(follow)["status"] == "ok"
    db = sqlite3.connect(":memory:")
    db.execute(f"CREATE TABLE scoped({num} INTEGER,{den} INTEGER)")
    for status in ("ok", "partial", "unavailable"):
        if status == "partial":
            rows[0][num] = None
        if status == "unavailable":
            for r in rows:
                r[den] = 0
                if ratio:
                    r.update(fg3a=0, fg3m=0, fgm=0)
        db.execute("DELETE FROM scoped")
        db.executemany(
            "INSERT INTO scoped VALUES(?,?)", [(r[num], r[den]) for r in rows]
        )
        count, a, b = db.execute(projection(metric, "ratio")).fetchone()
        py = aggregate(rows, metric, "ratio")
        result = client.post("/api/analytics/query", json=request).json()["results"][0]
        assert result["status"] == status
        valid = sorted(r["game_id"] for r in rows if r[num] is not None)
        assert (
            result["valid_digest"]
            == hashlib.sha256(
                json.dumps(valid, separators=(",", ":")).encode()
            ).hexdigest()
        )
        assert count == len(valid) == result["valid_games"] == py["valid_games"]
        assert result["observed_games"] == 7
        assert (
            a
            == result["numerator"]
            == py["numerator"]
            == count * (0 if ratio and b == 0 else x)
        )
        assert (
            b
            == result["denominator"]
            == py["denominator"]
            == count * (0 if status == "unavailable" else y)
        )
        if b:
            assert (
                result["value"]
                == py["value"]
                == pytest.approx(a / b, abs=1e-9, rel=1e-9)
            )
            assert result["display"] == display
        else:
            assert result["value"] is py["value"] is result["display"] is None
    db.close()


@pytest.mark.parametrize(
    "question,key,column",
    [
        ("What were Alex Example's total field goals made", "fgm", "fgm"),
        ("What were Alex Example's total three-point attempts", "fg3a", "fg3a"),
        ("What were Alex Example's total three-pointers made", "fg3m", "fg3m"),
        ("How many points per game did Alex Example average", "pts", "pts"),
    ],
)
def test_reference_count_grammar(question, key, column):
    warehouse = source()
    for row in warehouse.rows:
        row.update(fgm=4, fga=11, fg3m=2, fg3a=6)
    rows = [
        r
        for r in warehouse.rows
        if r["player_id"] == 1
        and r["season_type"] == "Regular Season"
        and r["season"] == "2024-25"
    ]
    expected = sum(row[column] for row in rows)
    if key == "pts":
        expected /= len(rows)
    service = agent(warehouse)
    query = question + " in the 2024-25 regular season?"
    reply = service.answer(query, conversation_id="trial")
    assert reply["status"] == "ok"
    evidence = reply["semantic_evidence"]
    assert evidence["metric"]["key"] == key
    assert evidence["rows"][0]["value"] == pytest.approx(expected)
    follow = service.answer("What about total assists?", conversation_id="trial")
    assert follow["semantic_evidence"]["rows"][0]["value"] == sum(
        row["ast"] for row in rows
    )
    assert service.answer(query[:-1] + " only in fourth quarters?")["status"] != "ok"


@pytest.mark.parametrize("key", TRIALS)
def test_transport(monkeypatch, key):
    from types import SimpleNamespace

    from app.repository import BigQueryWarehouseRepository
    from tests.test_reference_intelligence import config

    repo = BigQueryWarehouseRepository(config(), client=SimpleNamespace())
    warehouse = source()
    repo._governed_warehouse = warehouse
    for row in warehouse.rows:
        row.update(ast=8, tov=3, fg3a=4, fga=11, fg3m=1, fgm=4)
    games = sorted(
        r["game_id"]
        for r in warehouse.rows
        if r["player_id"] == 1
        and r["season"] == "2024-25"
        and r["season_type"] == "Regular Season"
    )
    alias, ratio, display = (
        ("AST/TO", 8 / 3, "2.667") if key == "ast_to" else ("3PAr", 4 / 11, "36.4%")
    )
    for dep, override in (
        (main.get_settings, config),
        (main.get_repository, lambda: repo),
        (main.get_agent_client, lambda: None),
    ):
        monkeypatch.setitem(main.app.dependency_overrides, dep, override)
    request = {
        "question": f"What was Alex Example's {alias} in the 2024-25 regular season?"
    }
    with TestClient(main.app) as client:
        normal, stream = [
            client.post("/api/agent/ask" + suffix + "?season=2024-25", json=request)
            for suffix in ("", "/stream")
        ]
    assert normal.status_code == stream.status_code == 200
    (final,) = [
        json.loads(line[6:])["payload"]
        for line in stream.text.splitlines()
        if line.startswith("data: ") and json.loads(line[6:]).get("type") == "final"
    ]
    assert normal.json()["semantic_evidence"] == final["semantic_evidence"]
    for payload in (normal.json(), final):
        assert payload["status"] == "ok" and display in payload["answer"]
        assert payload["claim_validation"]["error_count"] == 0
        assert payload["semantic_evidence"]["metric"]["key"] == key
        result = payload["semantic_evidence"]["rows"][0]
        assert sorted(result["game_ids"]) == games
        assert result["value"] == pytest.approx(ratio, rel=1e-9, abs=1e-9)


def test_clock_includes_failed_attempts(tmp_path, monkeypatch):
    from scripts import metric_trial as clock

    folder = tmp_path / "clock"
    pin = start(folder, TRIALS[0], "engineer")
    with pytest.raises(ValueError, match="start"):
        clock.finish(folder, "f" * 64)
    with pytest.raises(ValueError, match="frozen"):
        clock.finish(folder, pin)
    (folder / "trial.yml").write_text(CATALOG_PATH.read_text())
    monkeypatch.setattr(clock.subprocess, "run", lambda *a, **kw: None)
    clock.finish(folder, pin)
    assert [
        json.loads(x)["passed"]
        for x in (folder / "attempts.jsonl").read_text().splitlines()
    ] == [False, True]
    with pytest.raises(ValueError, match="completed"):
        clock.finish(folder, pin)
