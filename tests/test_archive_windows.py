"""Exercise the generated table function and Python on the same phase."""

import re
import sqlite3
from pathlib import Path

import pytest
from app.agent.analytics import MetricRequest, Scope, execute
from app.agent.semantics import COMPONENTS
from tests.test_analytics import sample


@pytest.mark.parametrize(
    "first,last,status",
    [
        (None, None, "ok"),
        ("2024-10-31", "2024-11-03", "unavailable"),
        ("2024-11-01", "2024-11-03", "ok"),
        ("2024-11-02", "2024-11-03", "ok"),
        ("2024-11-02", "2024-11-04", "unavailable"),
    ],
)
def test_archive_window_agrees_with_function(first, last, status):
    evidence = sample()
    # The other player establishes the beginning of coverage.
    evidence.rows[0]["player_id"] = 2
    evidence.rows[2]["ast"] = 2
    scope = Scope(player_id=1, season="2024-25", first=first, last=last)
    req = MetricRequest(
        metric="ast_to", scope=scope, baseline=Scope(player_id=1, season="2024-25")
    )
    result = execute(req, lambda _: (evidence, lambda: None))
    row = result["results"][0]
    assert row["status"] == status
    assert result["results"][1]["status"] == "ok"
    if status == "unavailable":
        assert result["difference"] is None

    sql = (
        Path("contracts/player_metric.sql")
        .read_text()
        .split("AS (\n", 1)[1]
        .rsplit("\n);", 1)[0]
    )
    sql = re.sub(r"\bp_(\w+)\b", r":\1", sql)
    db = sqlite3.connect(":memory:")
    db.create_function(
        "SAFE_DIVIDE", 2, lambda n, d: n / d if d and n is not None else None
    )
    db.execute("attach ':memory:' as nba_analytics")
    db.execute("""create table nba_analytics.release_status as select '2024-25' season,
        'Regular Season' season_type,'r' release_id,'2024-10-01' coverage_start,'2024-11-03' data_through""")
    fields = sorted(COMPONENTS)
    db.execute(
        "create table nba_analytics.fct_player_game(season,season_type,release_id,player_id,game_date,data_through,"
        + ",".join(fields)
        + ")"
    )
    for r in evidence.rows:
        args = [
            r["season"],
            r["season_type"],
            "r",
            r["player_id"],
            r["game_date"],
            "2024-11-03",
            *(r.get(k) for k in fields),
        ]
        db.execute(
            "insert into nba_analytics.fct_player_game values ("
            + ",".join("?" for _ in args)
            + ")",
            args,
        )
    params = dict(
        metric="ast_to",
        aggregation="ratio",
        player=1,
        season="2024-25",
        phase="Regular Season",
        first=first,
        last=last,
    )
    actual = db.execute(sql, params).fetchone()
    assert (actual[0], actual[-1]) == (status, row.get("value"))
    assert (
        db.execute(sql, dict(params, first=None, last="2024-11-03")).fetchone()[0]
        == "unavailable"
    )

    # Revocation removes the selector row even if all fact rows still exist.
    db.execute("DELETE FROM nba_analytics.release_status")
    assert (
        db.execute(sql, dict(params, first=None, last=None)).fetchone()[0]
        == "unavailable"
    )
