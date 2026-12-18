"""Execute the archive views and gates against synthetic historical releases."""

import json
import re
import sys
from types import SimpleNamespace

import duckdb
import pytest
from scripts import archive_analytics as archive

PROJECT = "analytics-sandbox"


def local(sql):
    sql = sql.replace(f"`{PROJECT}.", "").replace("`", "")
    sql = sql.replace("current_timestamp()", "current_timestamp")
    sql = sql.replace("float64", "double").replace("int64", "bigint")
    sql = sql.replace("is_nan(", "isnan(").replace("is_inf(", "isinf(")
    return sql.replace("]) as season", "]) as u(season)")


@pytest.fixture
def warehouse():
    db = duckdb.connect()
    db.execute("create schema nba_archive; create schema nba_analytics")
    db.execute("""create table nba_archive.release_selection as
      select season,'Regular Season' season_type, 'r' release_id, true as selected,
        true as approved, true as sealed, false as revoked, date '2023-10-01' coverage_start,
        date '2026-05-01' data_through, timestamp '2026-01-01' corrected_at,
        timestamp '2099-01-01' expires_at
      from (values ('2023-24'),('2024-25'),('2025-26')) as x(season);
      create table nba_archive.release_games as
        select season,season_type,release_id,'001' game_id,date '2025-10-12' game_date
        from nba_archive.release_selection;
      create table nba_archive.team_game as
        select g.*,team_id,team_abbr,opponent_team_id,2 team_pts from nba_archive.release_games g
        cross join (values (1,'A',2),(2,'B',1)) as t(team_id,team_abbr,opponent_team_id)""")
    for season in ("2023_24", "2024_25", "2025_26"):
        score = "'2'" if season == "2023_24" else "2"
        db.execute(f"""create table nba_archive.player_game_{season} as
            select *,team_id player_id,'Player' player_name,if(team_id=1,'B','A') opponent_abbr,
            'home' home_away,10 as min,'exact' minutes_precision,current_timestamp ingested_at_utc,
            {score} pts,1 ast,0 reb,0 oreb,0 dreb,0 blk,0 stl,0 pf,0 tov,
            1 fgm,1 fga,0 fg3m,0 fg3a,0 ftm,0 fta,0 plus_minus
            from nba_archive.team_game where season='{season.replace("_", "-")}'""")
    for name in archive.MODELS:
        db.execute(
            f"create view nba_analytics.{name} as "
            + local(archive.render(name, PROJECT))
        )
    yield db
    db.close()


def check(db, name):
    return db.execute(local(archive.render("analytics_" + name, PROJECT))).fetchall()


def test_archive_clean(warehouse):
    assert warehouse.execute(
        "select count(*) from nba_analytics.fct_player_game"
    ).fetchone() == (6,)
    for name in archive.CHECKS:
        violations = check(warehouse, name.removeprefix("analytics_"))
        if name == "analytics_seasons":
            # The small fixture reconciles internally but only supplies one game per season.
            assert sorted(violations) == [("2023-24",), ("2024-25",), ("2025-26",)]
        else:
            assert not violations


@pytest.mark.parametrize(
    "change",
    [
        "revoked=true",
        "expires_at=current_timestamp",
        "approved=false",
        "sealed=false",
        "release_id=''",
        "expires_at=null",
        "duplicate",
    ],
)
def test_invalid_selection_suppresses_scope(warehouse, change):
    if change == "duplicate":
        warehouse.execute("""insert into nba_archive.release_selection
          select * replace (true as revoked) from nba_archive.release_selection where season='2024-25'""")
    else:
        warehouse.execute(
            f"update nba_archive.release_selection set {change} where season='2024-25'"
        )
    assert warehouse.execute(
        "select count(*) from nba_analytics.fct_player_game where season='2024-25'"
    ).fetchone() == (0,)
    assert check(warehouse, "inventory")


@pytest.mark.parametrize(
    "mutation,gate",
    [
        (
            "delete from nba_archive.team_game where season='2024-25'; delete from nba_archive.player_game_2024_25",
            "inventory",
        ),
        ("update nba_archive.team_game set opponent_team_id=team_id", "reconcile"),
        ("update nba_archive.player_game_2024_25 set opponent_abbr='X'", "reconcile"),
        ("delete from nba_archive.team_game where team_id=1", "reconcile"),
        ("update nba_archive.player_game_2024_25 set pts=99", "reconcile"),
        (
            "insert into nba_archive.player_game_2024_25 select * from nba_archive.player_game_2024_25",
            "grain",
        ),
        ("update nba_archive.player_game_2024_25 set fgm=2", "components"),
        (
            "insert into nba_archive.release_games select * from nba_archive.release_games",
            "inventory",
        ),
    ],
)
def test_bad_archive(warehouse, mutation, gate):
    warehouse.execute(mutation)
    assert check(warehouse, gate)


def manifest():
    nodes = {}
    for name in (*archive.MODELS, *archive.CHECKS):
        kind = "model" if name in archive.MODELS else "test"
        path = archive.source(name)
        nodes[f"{kind}.nba_warehouse.{name}"] = dict(
            database=PROJECT,
            alias=name,
            original_file_path=str(path.relative_to(archive.ROOT)),
            raw_code=path.read_text(),
            schema="nba_analytics",
            config={"materialized": "view"},
            relation_name=f"`{PROJECT}`.`nba_analytics`.`{name}`",
        )
    return {"nodes": nodes}


@pytest.mark.parametrize(
    "field", ["database", "relation_name", "schema", "alias", "raw_code"]
)
def test_preflight_rejects_drift(field):
    m = manifest()
    m["nodes"]["model.nba_warehouse.release_status"][field] = "unexpected"
    with pytest.raises(ValueError):
        archive.plan(m, PROJECT)


def test_isolated_install_does_not_overwrite_or_skip_checks():
    steps = archive.plan(manifest(), PROJECT)
    statements = []

    def query(sql, **kwargs):
        statements.append(sql)
        assert not kwargs["job_config"].use_query_cache
        assert kwargs["job_config"].maximum_bytes_billed == 100
        return SimpleNamespace(
            job_id="j", total_bytes_billed=1, result=lambda **kw: [{"violations": 1}]
        )

    client = SimpleNamespace(project=PROJECT, query=query)
    with pytest.raises(ValueError):
        archive.install(client, manifest(), approved="unreviewed", cap=100)
    other = SimpleNamespace(project="other-sandbox", query=query)
    with pytest.raises(ValueError, match="misplaced node"):
        archive.install(other, manifest(), approved=archive.fingerprint(steps), cap=100)
    assert not statements
    assert all("OR REPLACE" not in step["sql"] for step in steps)
    assert all(
        name.startswith(PROJECT + ".")
        for step in steps
        for name in re.findall("`([^`]+)`", step["sql"])
    )
    with pytest.raises(ValueError, match="check failed"):
        archive.install(
            client, manifest(), approved=archive.fingerprint(steps), cap=100
        )
    assert len(statements) == 4
    assert all("TABLE FUNCTION" not in sql for sql in statements)


def test_all_twenty_queries_against_generated_function(warehouse):
    from scripts.archive_benchmark import workload

    db = warehouse
    db.execute("create macro safe_divide(a,b) as a/nullif(b,0)")
    sql = local(archive.plan(manifest(), PROJECT)[-1]["sql"])
    body = sql.split("AS (\nWITH ", 1)[1]
    db.execute(
        """CREATE MACRO nba_analytics.player_metric(p_metric,p_aggregation,
              p_player,p_season,p_phase,p_first,p_last) AS TABLE (WITH """
        + body
    )
    db.execute("""update nba_archive.player_game_2025_26 set tov=1,fg3a=1,fga=2;
        insert into nba_archive.player_game_2025_26 select * replace('away' as home_away,
        '002' as game_id, date '2025-10-13' as game_date,4 as pts,2 as fgm,3 as fga)
        from nba_archive.player_game_2025_26;""")
    expected = [
        3,
        1,
        0,
        6,
        2,
        3 / 5,
        0,
        10,
        1,
        2 / 5,
        2,
        4,
        3,
        3,
        1,
        0,
        0,
        None,
        None,
        None,
    ]
    for (name, query), value in zip(
        workload(PROJECT, 1).items(), expected, strict=True
    ):
        result = db.execute(local(query)).fetchall()
        assert len(result) == 1
        status, actual, release = result[0]
        assert status == ("ok" if value is not None else "unavailable"), name
        assert actual == pytest.approx(value) if value is not None else actual is None
        if name in ("unavailable-01", "unavailable-03"):
            assert release is None
        else:
            assert release == ("r/r" if name.startswith("compare") else "r")


def test_install_requires_nonempty_digest(tmp_path, monkeypatch, capsys):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest()))
    argv = ["archive_analytics", "--manifest", str(path), "--project", PROJECT]
    monkeypatch.setattr(sys, "argv", argv)
    archive.main()
    assert json.loads(capsys.readouterr().out)["sha256"]
    argv.extend(["--install-sandbox", "", "--job-byte-cap", "1000000"])
    with pytest.raises(SystemExit) as error:
        archive.main()
    assert error.value.code == 2
    assert not capsys.readouterr().out


def test_complete_schedules(warehouse):
    # Construct 82 games per team, then keep 1,230 games but shift a team slot.
    warehouse.execute("""delete from nba_archive.team_game;
    insert into nba_archive.team_game
    select s.season,s.season_type,s.release_id,cast(i as varchar),
           cast(substr(s.season,1,4)||'-10-12' as date),
           i%15+15*k+1, 'team-'||cast(i%15+15*k+1 as varchar),
           i%15+15*(1-k)+1, 2
    from nba_archive.release_selection s cross join range(1230) g(i) cross join range(2) t(k)""")
    assert not check(warehouse, "seasons")
    warehouse.execute("""update nba_archive.team_game set team_id=2,team_abbr='team-2'
    where season='2025-26' and game_id='0' and team_id=1""")
    assert check(warehouse, "seasons") == [("2025-26",)]
