import hashlib
import json
from copy import deepcopy

import pytest
from app.agent.analytics import MetricRequest, execute
from app.agent.semantics import SemanticError
from app.agent.shots import KEY, Archive, player_result
from tests.test_reference_intelligence import agent, source

SEASON = "2024-25"
PHASE = "Regular Season"
QUESTION = "Alex Example corner three percentage in the last 10 appearances in the 2024-25 regular season"


def sample():
    w = source()
    w.coverage = [(SEASON, PHASE, "2025-01-11")]
    w.rows = []
    games = []
    for i in range(1, 12):
        day = f"2025-01-{i:02}"
        gid = f"{i:03}"
        n = 0 if i == 11 else 1
        made = bool(i % 2)
        w.rows.append(
            dict(
                player_id=1,
                player_name="Alex Example",
                season=SEASON,
                season_type=PHASE,
                game_date=day,
                game_id=gid,
                team_abbr="AAA",
                fga=n,
                fgm=int(made) * n,
                fg3a=n,
                fg3m=int(made) * n,
            )
        )
        shot = dict(
            event_id="1",
            player_id=1,
            team="AAA",
            points=3,
            zone="left_corner",
            period=5 if i == 10 else 1,
            clock_ms=39000,
            made=made,
        )
        games.append(
            dict(
                game_id=gid, game_date=day, revision="a" * 64, shots=[shot] if n else []
            )
        )
    return w, dict(
        membership_sha256=hashlib.sha256(
            json.dumps(
                [
                    [
                        r[k]
                        for k in (
                            "game_id",
                            "game_date",
                            "player_id",
                            "team_abbr",
                            "fga",
                            "fgm",
                            "fg3a",
                            "fg3m",
                        )
                    ]
                    for r in w.rows
                ],
                separators=(",", ":"),
            ).encode()
        ).hexdigest(),
        schema_version="shot_events/1",
        season=SEASON,
        phase=PHASE,
        data_through="2025-01-11",
        games=games,
    )


def test_ask_and_typed_match_on_verified_window(tmp_path, monkeypatch):
    w, data = sample()
    path = tmp_path / "events.json"
    path.write_text(json.dumps(data))
    monkeypatch.setenv("NBA_SHOT_ARCHIVE_PATH", str(path))
    monkeypatch.setenv(
        "NBA_SHOT_ARCHIVE_SHA256", hashlib.sha256(path.read_bytes()).hexdigest()
    )
    monkeypatch.setenv("NBA_SHOT_ARCHIVE_UNTIL", "2099-01-01T00:00:00+00:00")
    req = MetricRequest.model_validate(
        dict(metric=KEY, scope=dict(season=SEASON, player_id=1))
    )
    row = execute(req, lambda s: (w.load([SEASON])[1], lambda: None))["results"][0]
    assert (
        row["display"] == "44.4%"
        and row["denominator"] == 9
        and row["game_ids"][-1] == "002"
    )
    result = agent(w).answer(QUESTION)
    assert result.get("shot_evidence") == row, result["answer"]
    assert "44.4%" in result["answer"]

    def revoked():
        raise SemanticError("source_removed", "expired")

    with pytest.raises(SemanticError):
        execute(req, lambda s: (w.load([SEASON])[1], revoked))
    a = agent(w)
    a.conversation_store.append_turn(
        "pin",
        question="old",
        answer="old",
        max_turns=5,
        context={"publication_id": "pub_123456789abcdeff"},
    )
    assert a.answer(QUESTION, conversation_id="pin")["status"] != "ok"
    w.rows.pop(-2)
    assert agent(w).answer(QUESTION)["status"] != "ok"
    path.write_text("{}")
    assert "44.4%" not in agent(w).answer(QUESTION)["answer"]


def test_corrections_missing_games_and_wrong_shooter():
    w, data = sample()

    def run(d):
        return player_result(w.load([SEASON])[1], Archive.model_validate(d), 1)

    corrected = deepcopy(data)
    corrected["games"][2]["shots"][0]["zone"] = "above_break"
    assert run(corrected)["numerator"] == 3
    for game in corrected["games"]:
        for shot in game["shots"]:
            shot["zone"] = "above_break"
    assert run(corrected)["reason"] == "zero_attempts"
    for change in ("missing", "duplicate", "orphan", "box", "clock"):
        altered = deepcopy(data)
        game = altered["games"][-2]
        if change == "missing":
            altered["games"].pop()
        if change == "duplicate":
            game["shots"] *= 2
        if change == "orphan":
            game["shots"][0]["player_id"] = 9
        if change == "box":
            game["shots"][0]["made"] = True
        if change == "clock":
            game["shots"][0]["clock_ms"] = 399000
        with pytest.raises(SemanticError):
            run(altered)


@pytest.mark.parametrize(
    "change", ["missing", "duplicate", "extra", "wrong_date", "corrupt_make"]
)
def test_outside_window_inventory(change):
    w, data = sample()
    games = data["games"]
    if change == "missing":
        games.pop(0)
    elif change == "duplicate":
        games.append(deepcopy(games[0]))
    elif change == "extra":
        games.append(dict(games[0], game_id="012"))
    elif change == "wrong_date":
        games[0]["game_date"] = "2025-01-02"
    else:
        games[0]["shots"][0]["made"] = False

    def run():
        return player_result(w.load([SEASON])[1], Archive.model_validate(data), 1)

    if change == "corrupt_make":
        assert run()["status"] == "ok"
    else:
        with pytest.raises(SemanticError):
            run()


def test_phase_inventory_sql():
    import sqlite3
    from pathlib import Path

    w, data = sample()
    db = sqlite3.connect(":memory:")
    db.execute("attach ':memory:' as nba_archive")
    db.executescript("""
        create table verified as select '2024-25' season,'Regular Season' season_type,'facts' release_id,'shots' event_release;
        create table actual as select *, '' game_id,'' game_date from verified where 0;
        create table nba_archive.shot_games as select *,1 reconciled from actual;
    """)
    for g in data["games"]:
        db.execute(
            "insert into actual select *,?,? from verified",
            (g["game_id"], g["game_date"]),
        )
    db.execute("insert into nba_archive.shot_games select *,1 from actual")
    db.execute("insert into actual select * from actual")  # multiple players per game
    body = Path("dbt/models/analytics/shot_coverage.sql").read_text()
    fragment = body.split("), supplied as (", 1)[1].split("), events as (", 1)[0]
    sql = (
        "with supplied as ("
        + fragment.replace("except distinct", "except").replace("`", "")
        + ") select count(*) from inventory"
    )
    assert db.execute(sql).fetchone() == (11,)
    for mutation in [
        "delete from nba_archive.shot_games where game_id='001'",
        "insert into nba_archive.shot_games select * from nba_archive.shot_games where game_id='001'",
        "insert into nba_archive.shot_games select *, '012','2025-01-11',1 from verified",
        "update nba_archive.shot_games set game_date='2025-01-02' where game_id='001'",
    ]:
        db.execute("savepoint base")
        db.execute(mutation)
        assert db.execute(sql).fetchone() == (0,)
        db.execute("rollback to base")
    # Matching pairs alone must not legitimize two dates for one game.
    db.execute("insert into actual select *, '001','2025-01-02' from verified")
    db.execute(
        "insert into nba_archive.shot_games select *, '001','2025-01-02',1 from verified"
    )
    assert db.execute(sql).fetchone() == (0,)


def test_sql_window_and_coverage_match():
    import sqlite3
    from pathlib import Path

    w, data = sample()
    db = sqlite3.connect(":memory:")
    db.execute("attach ':memory:' as nba_analytics")
    db.execute(
        "create table nba_analytics.fct_player_game(season,season_type,release_id,game_id,player_id,game_date,fga,fgm,fg3a,fg3m)"
    )
    db.execute(
        "create table nba_analytics.shot_coverage(season,season_type,release_id,game_id,event_release)"
    )
    db.execute(
        "create table nba_analytics.fct_shot_event(season,season_type,release_id,game_id,event_release,player_id,event_id,made,points,zone)"
    )
    for r, g in zip(w.rows, data["games"], strict=True):
        keys = (SEASON, PHASE, "facts", g["game_id"])
        db.execute(
            "insert into nba_analytics.fct_player_game values (?,?,?,?,?,?,?,?,?,?)",
            (*keys, 1, g["game_date"], r["fga"], r["fgm"], r["fg3a"], r["fg3m"]),
        )
        db.execute(
            "insert into nba_analytics.shot_coverage values(?,?,?,?,?)",
            (*keys, "shots"),
        )
        for s in g["shots"]:
            db.execute(
                "insert into nba_analytics.fct_shot_event values(?,?,?,?,?,?,?,?,?,?)",
                (*keys, "shots", 1, s["event_id"], s["made"], s["points"], s["zone"]),
            )

    def run():
        return db.execute(
            Path("contracts/corner_three_last10.sql").read_text(),
            dict(player_id=1, season=SEASON, phase=PHASE),
        ).fetchone()

    assert run() == ("ok", 4 / 9)
    db.execute(
        "update nba_analytics.fct_shot_event set zone='above_break' where game_id='003'"
    )
    assert run() == ("ok", 3 / 8)
    db.execute("update nba_analytics.fct_shot_event set zone='above_break'")
    assert run() == ("unavailable", None)
    db.execute("update nba_analytics.fct_shot_event set zone='left_corner'")
    db.execute("delete from nba_analytics.shot_coverage where game_id='011'")
    assert run() == ("unavailable", None)


def test_rejects_complete_date_pair_and_duplicate_appearance():
    req = MetricRequest.model_validate(
        dict(
            metric=KEY,
            scope=dict(
                season=SEASON, player_id=1, first="2025-01-01", last="2025-01-10"
            ),
        )
    )
    with pytest.raises(SemanticError, match="ten appearances"):
        execute(req, lambda scope: pytest.fail("Dated scope reached the resolver"))
    w, data = sample()
    w.rows.append(w.rows[-1].copy())
    with pytest.raises(SemanticError, match="Duplicate"):
        player_result(w.load([SEASON])[1], Archive.model_validate(data), 1)


def test_cached_shot_query_rechecks_live_approval_and_evidence(tmp_path, monkeypatch):
    from app.agent import shots

    w, data = sample()
    path = tmp_path / "shots.json"
    path.write_text(json.dumps(data))
    pin = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setenv("NBA_SHOT_ARCHIVE_PATH", str(path))
    monkeypatch.setenv("NBA_SHOT_ARCHIVE_SHA256", pin)
    monkeypatch.setenv("NBA_SHOT_ARCHIVE_UNTIL", "2099-01-01T00:00:00Z")
    shots._read_archive.cache_clear()
    shots._membership_digest.cache_clear()

    def load():
        return w.load([SEASON])[1]

    def query(loader=load):
        return shots.query(SEASON, PHASE, loader, pid=1)

    assert query() == query()
    assert shots._read_archive.cache_info().misses == 1
    assert shots._membership_digest.cache_info().hits == 1

    def simultaneous():
        with pytest.raises(SemanticError) as busy:
            query(lambda: pytest.fail("second query reached the warehouse"))
        assert busy.value.code == "shot_archive_busy"
        return load()

    assert query(simultaneous)["display"] == "44.4%"
    w.rows[0]["fga"] += 1
    with pytest.raises(SemanticError):
        query()
    w.rows[0]["fga"] -= 1

    def withdraw():
        monkeypatch.delenv("NBA_SHOT_ARCHIVE_SHA256")
        return load()

    with pytest.raises(SemanticError):
        query(withdraw)
    monkeypatch.setenv("NBA_SHOT_ARCHIVE_SHA256", pin)
    monkeypatch.setenv("NBA_SHOT_ARCHIVE_UNTIL", "2000-01-01T00:00:00Z")
    with pytest.raises(SemanticError):
        query()
    monkeypatch.setenv("NBA_SHOT_ARCHIVE_UNTIL", "2099-01-01T00:00:00Z")

    def replace_file():
        other = tmp_path / "replacement.json"
        other.write_bytes(b"x" * path.stat().st_size)
        other.replace(path)
        return load()

    with pytest.raises(SemanticError):
        query(replace_file)
    with pytest.raises(SemanticError):
        query()
    path.write_text(json.dumps(data, indent=2))
    monkeypatch.setenv(
        "NBA_SHOT_ARCHIVE_SHA256", hashlib.sha256(path.read_bytes()).hexdigest()
    )
    assert query()["display"] == "44.4%"
