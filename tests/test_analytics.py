import sqlite3
from pathlib import Path

import pytest
from app.agent.analytics import MetricRequest, Scope, execute
from app.agent.analytics_sql import generate, projection
from app.agent.semantics import (
    COMPONENTS,
    Evidence,
    SemanticError,
    aggregate,
    load_contract,
)
from fastapi.testclient import TestClient
from tests.test_reference_intelligence import agent, source


def sample():
    key = ("2024-25", "Regular Season")
    rows = [
        dict(
            player_id=1,
            game_id=f"00{i}",
            season=key[0],
            season_type=key[1],
            game_date=f"2024-11-0{i}",
            team_abbr="AAA",
            player_name="Alex Example",
            ast=a,
            tov=t,
        )
        for i, (a, t) in enumerate([(8, 2), (4, 0), (None, 3)], 1)
    ]
    return Evidence(
        rows, frozenset([key]), "fixture", "pinned", {key: "2024-11-03"}, complete=True
    )


def test_compiler_matches_every_formula_on_shared_valid_set():
    db = sqlite3.connect(":memory:")
    fields = sorted(COMPONENTS)
    db.execute("CREATE TABLE scoped (" + ",".join(f + " REAL" for f in fields) + ")")
    rows = [dict.fromkeys(fields, x) for x in (1, 2, None, 0)]
    rows[0]["ast"] = 7
    rows[2]["ast"] = 4
    for i, r in enumerate(rows):
        r["game_id"] = str(i)
        db.execute(
            "INSERT INTO scoped VALUES (" + ",".join("?" for _ in fields) + ")",
            [r[f] for f in fields],
        )
    for metric in load_contract().metrics.values():
        for agg in metric.aggregations:
            n, num, den = db.execute(projection(metric, agg)).fetchone()
            result = aggregate(rows, metric, agg)
            assert n == result["valid_games"]
            assert num == pytest.approx(result["numerator"])
            assert (
                den == pytest.approx(result["denominator"])
                if den is not None
                else result["denominator"] is None
            )
    for path, sql in generate().items():
        assert Path(path).read_text() == sql


def test_coverage_and_authority():
    e = sample()
    scope = Scope(player_id=1, season="2024-25")
    req = MetricRequest(metric="ast_to", scope=scope, baseline=scope)
    response = execute(req, lambda s: (e, lambda: None))
    row = response["results"][0]
    assert (
        row["status"],
        row["display"],
        row["valid_games"],
        row["observed_games"],
    ) == ("partial", "6.000", 2, 3)
    assert response["difference"] is None
    e.rows[0]["tov"] = 0
    assert (
        execute(req, lambda s: (e, lambda: None))["results"][0]["status"]
        == "unavailable"
    )

    def revoke():
        raise SemanticError("authority_changed", "changed")

    with pytest.raises(SemanticError):
        execute(req, lambda s: (e, revoke))


def test_typed_query_and_discovery(monkeypatch):
    from app import main

    monkeypatch.setattr(main, "_warehouse_repository", lambda *_: object())
    monkeypatch.setattr(main, "load_research_evidence", lambda *_: sample())
    client = TestClient(main.app)
    assert client.get("/api/analytics/metrics?q=ast%2Fto").json()["metrics"][0][
        "operations"
    ] == ["summary", "compare"]
    body = dict(metric="ast_to", scope=dict(player_id=1, season="2024-25"))
    r = client.post("/api/analytics/query", json=body)
    row = r.json()["results"][0]
    assert row["display"] == "6.000"
    assert row["release_id"] == "pinned"
    assert row["authority"] == dict(
        source="gold_warehouse", snapshot_id="pinned", uses_archive_release_status=False
    )
    assert r.headers["cache-control"] == "no-store"
    assert (
        client.post(
            "/api/analytics/query", json={**body, "sql": "SELECT 1"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/analytics/query",
            json={**body, "baseline": dict(player_id=1, season="2023-24")},
        ).json()["status"]
        == "unavailable"
    )


def test_ask_rate_without_rank_or_percent():
    warehouse = source()
    for row in warehouse.rows:
        row.update(ast=8, tov=3)
    a = agent(warehouse)
    answer = a.answer(
        "What was Alex Example's assists per turnover in the 2024-25 regular season?"
    )
    assert "2.667" in answer["answer"] and "%" not in answer["answer"]
    assert answer["claim_validation"]["error_count"] == 0
    assert answer["semantic_evidence"]["rows"][0]["rank"] is None
    withheld = a.answer("Top 5 players by AST/TO in the 2024-25 regular season")
    assert not withheld["tables"]


def test_current_release_rechecks_active_pointer_and_dates(monkeypatch):
    from dataclasses import replace

    from app import main
    from app.agent.publication_ask_source import PublicationAskSource
    from app.seasons import DEFAULT_SEASON

    season = DEFAULT_SEASON
    day = season[:4] + "-11-01"
    key = (season, "Regular Season")
    e = replace(
        sample(),
        rows=[dict(sample().rows[0], season=season, game_date=day)],
        data_through={key: day},
        covered_scopes=frozenset([key]),
    )

    def pub(pid):
        return PublicationAskSource(
            e,
            dict(
                scope=dict(season=season, phase=key[1], first=day, last=day),
                publication_id=pid,
                freshness={},
            ),
        )

    queue = iter([pub("one"), pub("one"), pub("one"), pub("one"), pub("two"), None])

    def read(pid):
        assert pid is None
        return next(queue)

    for name, value in dict(
        production_publication_enabled=True,
        ask_publication_source=read,
        ask_publication_serving_mode="serve",
    ).items():
        monkeypatch.setattr(main.app.state, name, value, raising=False)
    client = TestClient(main.app)
    body = dict(metric="ast_to", scope=dict(player_id=1, season=season))

    def query():
        return client.post("/api/analytics/query", json=body).json()

    assert query()["results"][0]["reason"] == "explicit_window_required"
    body["scope"].update(first=day, last=day)
    active = query()["results"][0]
    assert active["display"] == "4.000"
    assert active["authority"]["publication_id"] == "one"
    assert active["authority"]["source"] == "player_publication"
    assert query() == dict(status="unavailable", reason="authority_changed")
    assert query()["status"] == "unavailable"


def test_views_bound_coverage():
    for name, alias in [("fct_team_game", "t"), ("fct_player_game", "a")]:
        sql = Path(f"dbt/models/analytics/{name}.sql").read_text()
        condition = sql.rsplit("where ", 1)[1]
        db = sqlite3.connect(":memory:")
        days = db.execute(
            f"with rows(game_date) as (values (NULL),(0),(1),(2),(3)) select game_date from rows {alias} cross join (select 1 coverage_start,2 data_through) s where {condition}"
        ).fetchall()
        assert days == [(1,), (2,)]


def test_empty_components_excluded_from_membership():
    e = sample()
    e.rows[2]["ast"] = ""
    req = MetricRequest(metric="ast_to", scope=Scope(player_id=1, season="2024-25"))
    row = execute(req, lambda s: (e, lambda: None))["results"][0]
    assert row["valid_digest"] != row["observed_digest"]
    assert row["valid_games"] == 2


def test_attempt_share_is_pooled_across_appearances():
    e = sample()
    for r, (fg3a, fga) in zip(e.rows, [(1, 2), (2, 8), (None, 5)]):
        r.update(fg3a=fg3a, fga=fga)
    req = MetricRequest(
        metric="three_point_attempt_rate", scope=Scope(player_id=1, season="2024-25")
    )

    def query():
        return execute(req, lambda _: (e, lambda: None))["results"][0]

    row = query()
    assert (row["status"], row["display"], row["valid_games"]) == (
        "partial",
        "30.0%",
        2,
    )
    for r in e.rows:
        r.update(fg3a=0, fga=0)
    assert query()["status"] == "unavailable"


@pytest.mark.parametrize(
    "phrase", ["three point attempt rate", "three-point attempt rate", "3PAr"]
)
def test_ask_attempt_rate(phrase):
    w = source()
    for r in w.rows:
        r.update(fg3a=4, fga=11, fgm=3, fg3m=1)
    a = agent(w)
    answer = a.answer(
        f"What was Alex Example's {phrase} in the 2024-25 regular season?"
    )
    assert "36.4%" in answer["answer"] and "%%" not in answer["answer"]
    assert answer["claim_validation"]["error_count"] == 0
    row = answer["semantic_evidence"]["rows"][0]
    assert row["value"] == pytest.approx(4 / 11) and row["rank"] is None
    assert not a.answer(f"Top 5 players by {phrase} in the 2024-25 regular season")[
        "tables"
    ]


@pytest.mark.parametrize("metric", ["3PAr", "three-point attempt rate", "AST/TO"])
def test_no_substitution_of_general_scorecards(metric):
    w = source()
    for r in w.rows:
        r.update(fg3a=3 + r["player_id"], fga=11, fg3m=1, fgm=4, ast=8, tov=3)
    reply = agent(w).answer(
        f"Compare Alex Example and Blair Sample by {metric} in the 2024-25 regular season"
    )
    assert reply["status"] == "ok", reply["answer"]
    section = reply["semantic_evidence"]["comparison_sections"][0]
    assert section["key"] == "requested"
    assert reply["answer"].startswith(section["description"])
    assert reply["claim_validation"]["error_count"] == 0
    if metric == "AST/TO":
        assert "2.667" in section["description"]
    else:
        assert "36.4%" in section["description"] and "45.5%" in section["description"]


def test_total_comparison_and_partial_inputs():
    w = source()
    for r in w.rows:
        r.update(ast=2)
    q = "Compare total assists for Alex Example and Blair Sample in the 2024-25 regular season"

    def detail():
        reply = agent(w).answer(q)
        return reply["semantic_evidence"]["comparison_sections"][0]["metrics"][0]

    row = detail()
    assert row["left"]["value"] == 14 and row["right"]["value"] == 4
    for r in w.rows:
        if r["player_id"] == 1:
            r.update(ast=None)
    row = detail()
    assert row["left"]["value"] is None and "withheld" in row["comparison"]


def test_ask_attempt_rate_season_comparison():
    answer = agent(source()).answer(
        "Compare Alex Example's three point attempt rate in the 2024-25 regular season versus the 2023-24 regular season."
    )
    assert answer["status"] == "ok"
    assert "30.0%" in answer["answer"] and "33.3%" in answer["answer"]
    assert answer["claim_validation"]["error_count"] == 0


@pytest.mark.parametrize(
    "phrase,key",
    [
        ("3-point attempts", "fg3a"),
        ("3-pointers made", "fg3m"),
        ("two-point attempts", None),
        ("touches", None),
    ],
)
def test_comparison_requires_whole_metric(phrase, key):
    reply = agent(source()).answer(
        f"Compare Alex Example and Blair Sample by total {phrase} in the 2024-25 regular season"
    )
    if key:
        row = reply["semantic_evidence"]["comparison_sections"][0]["metrics"][0]
        assert row["metric_key"] == key
    else:
        assert reply["status"] != "ok" and not reply["tables"]


def test_rate_suggestions_replace_the_original_metric():
    a = agent(source())
    rate = a.answer(
        "Compare Alex Example and Blair Sample by 3PAr in the 2024-25 regular season"
    )
    assert len(rate["followups"]) == 2
    assert "attempt rate" in rate["semantic_evidence"]["context_question"]
    for suggestion in rate["followups"]:
        assert "attempt rate" not in suggestion
        assert a.answer(suggestion)["status"] == "ok"


@pytest.mark.parametrize("phrase", ["totals", "season totals", "in total"])
def test_general_totals_keep_comparison_scorecard(phrase):
    reply = agent(source()).answer(
        f"Compare Alex Example and Blair Sample {phrase} in the 2024-25 regular season"
    )
    assert reply["status"] == "ok", reply["answer"]
    assert reply["tables"]
    assert all(
        s["key"] != "requested"
        for s in reply["semantic_evidence"]["comparison_sections"]
    )


@pytest.mark.parametrize(
    "phrase", ["total points", "points in total", "by points in total"]
)
def test_exact_total_uses_integer_count(phrase):
    reply = agent(source()).answer(
        f"Compare Alex Example and Blair Sample {phrase} in the 2024-25 regular season"
    )
    assert reply["status"] == "ok", reply["answer"]
    section = reply["semantic_evidence"]["comparison_sections"][0]
    row = section["metrics"][0]
    assert row["metric_key"] == "pts" and row["unit"] == "total"
    assert row["left"]["requested_decimals"] == 0
    assert f"Alex Example {row['left']['value']:.0f} (" in section["description"]
    assert reply["claim_validation"]["error_count"] == 0


@pytest.mark.parametrize(
    "phrase",
    [
        "total rebounds and assists",
        "two-point attempts in total",
        "total touches",
        "paint points in total",
        "touches totals",
    ],
)
def test_ambiguous_or_unsupported_totals_still_clarify(phrase):
    reply = agent(source()).answer(
        f"Compare Alex Example and Blair Sample {phrase} in the 2024-25 regular season"
    )
    assert reply["status"] != "ok" and not reply["tables"]


def test_archive_evidence_cache_reuses_validated_evidence(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from app import main

    loads = []

    def load(settings, repo, season):
        loads.append((repo, season))
        return sample()

    monkeypatch.setattr(main, "load_research_evidence", load)
    monkeypatch.setattr(main, "_ANALYTICS_ARCHIVES", main.OrderedDict())
    clock = [100.0]
    monkeypatch.setattr(main.time, "monotonic", lambda: clock[0])
    settings = SimpleNamespace(agent_cache_ttl_seconds=300, research_snapshot_path=None)
    repo, other = object(), object()

    first = main._analytics_archive_evidence(settings, repo, "2024-25")
    assert main._analytics_archive_evidence(settings, repo, "2024-25") is first
    assert len(loads) == 1
    # Another season or repository is a separate entry.
    main._analytics_archive_evidence(settings, repo, "2023-24")
    main._analytics_archive_evidence(settings, other, "2024-25")
    assert len(loads) == 3
    # Entries expire with the agent cache lifetime.
    clock[0] += 300
    main._analytics_archive_evidence(settings, repo, "2024-25")
    assert len(loads) == 4
    # A zero lifetime disables reuse.
    settings.agent_cache_ttl_seconds = 0
    main._analytics_archive_evidence(settings, repo, "2024-25")
    main._analytics_archive_evidence(settings, repo, "2024-25")
    assert len(loads) == 6

    # Snapshot mode reloads when the file is replaced.
    settings.agent_cache_ttl_seconds = 300
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text("{}")
    settings.research_snapshot_path = str(snapshot)
    main._analytics_archive_evidence(settings, None, "2024-25")
    main._analytics_archive_evidence(settings, None, "2024-25")
    assert len(loads) == 7
    replacement = tmp_path / "replacement.json"
    replacement.write_text('{"changed": true}')
    replacement.replace(snapshot)
    main._analytics_archive_evidence(settings, None, "2024-25")
    assert len(loads) == 8


def test_archive_evidence_cache_separates_source_policies(monkeypatch):
    from types import SimpleNamespace

    from app import main

    loads = []
    monkeypatch.setattr(
        main, "load_research_evidence", lambda *a: loads.append(a) or sample()
    )
    monkeypatch.setattr(main, "_ANALYTICS_ARCHIVES", main.OrderedDict())
    policies = iter([object(), object()])
    import app.agent.source_policy as source_policy

    monkeypatch.setattr(source_policy, "get_source_policy", lambda _: next(policies))
    settings = SimpleNamespace(agent_cache_ttl_seconds=300, research_snapshot_path=None)
    repo = object()
    main._analytics_archive_evidence(settings, repo, "2024-25")
    main._analytics_archive_evidence(settings, repo, "2024-25")
    assert len(loads) == 2


@pytest.mark.parametrize("enabled", [False, True])
def test_query_uses_configured_formula_cache(monkeypatch, enabled):
    from dataclasses import replace

    import app.agent.analytics as analytics
    from app import main
    from app.agent.formulas import FORMULA_CACHE
    from app.config import get_settings

    seen = []
    real = analytics.execute
    monkeypatch.setattr(
        analytics, "execute", lambda *a: seen.append(FORMULA_CACHE.get()) or real(*a)
    )
    monkeypatch.setattr(main, "_warehouse_repository", lambda *_: object())
    monkeypatch.setattr(main, "load_research_evidence", lambda *_: sample())
    main.app.dependency_overrides[get_settings] = lambda: replace(
        get_settings(), ask_formula_cache_enabled=enabled
    )
    try:
        body = dict(metric="ast_to", scope=dict(player_id=1, season="2024-25"))
        r = TestClient(main.app).post("/api/analytics/query", json=body)
    finally:
        main.app.dependency_overrides.pop(get_settings, None)
    assert r.json()["results"][0]["display"] == "6.000"
    assert seen == [enabled]
