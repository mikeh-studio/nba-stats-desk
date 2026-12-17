"""Opt-in immutable archive. Only independently approved complete games contribute."""

import hashlib
import json
import os
import re
import stat
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.clock import utc_timestamp
from app.agent.payload import answer_payload
from app.agent.semantics import SemanticError, resolve_entity
from app.seasons import DEFAULT_SEASON, SEASONS

KEY = "corner_three_last10"
DEFINITION = dict(
    key=KEY,
    version=1,
    label="Corner three percentage, last ten appearances",
    description="Pooled makes and attempts in the ten most recent appearances with complete game coverage.",
    unit="ratio",
    scale=100,
    decimals=1,
    operations=["summary"],
    aggregations=["ratio"],
    components=["corner_makes", "corner_attempts"],
    aliases=["corner three percentage"],
    availability="requires_approved_shot_archive",
)


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Shot(Record):
    event_id: str = Field(min_length=1, max_length=128)
    player_id: int = Field(gt=0)
    team: str = Field(pattern="^[A-Z]{3}$")
    period: int = Field(ge=1, le=20)
    clock_ms: int = Field(ge=0, le=720000)
    made: bool
    points: int = Field(ge=2, le=3)
    zone: Literal["left_corner", "right_corner", "above_break", "two"]


class Game(Record):
    game_id: str = Field(min_length=1, max_length=64)
    game_date: str
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    shots: list[Shot] = Field(max_length=1000)


class Archive(Record):
    schema_version: Literal["shot_events/1"]
    season: str
    phase: Literal["Regular Season", "Playoffs"]
    data_through: str
    membership_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    games: list[Game] = Field(min_length=1, max_length=1600)


def require(condition):
    if not condition:
        raise SemanticError(
            "unsupported_coverage", "Verified shot coverage unavailable"
        )


_MAX_BYTES = 64 * 1024 * 1024
_query_slot = Lock()


def _identity(info):
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= _MAX_BYTES)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _selection():
    """Always check the live operator approval, including on cache hits."""
    path = Path(os.environ["NBA_SHOT_ARCHIVE_PATH"])
    digest = os.environ["NBA_SHOT_ARCHIVE_SHA256"]
    deadline = datetime.fromisoformat(os.environ["NBA_SHOT_ARCHIVE_UNTIL"])
    identity = _identity(path.stat())
    require(utc_timestamp() < deadline)
    return path, digest, identity


@lru_cache(maxsize=1)
def _read_archive(path, digest, identity):
    with path.open("rb") as f:
        require(_identity(os.fstat(f.fileno())) == identity)
        raw = f.read(_MAX_BYTES + 1)
        require(_identity(os.fstat(f.fileno())) == identity)
    require(len(raw) == identity[2] and hashlib.sha256(raw).hexdigest() == digest)
    return Archive.model_validate_json(raw)


@lru_cache(maxsize=1)
def _membership_digest(rows):
    # Key by the exact current values, never just a mutable snapshot label.
    return hashlib.sha256(
        json.dumps(sorted(rows), separators=(",", ":")).encode()
    ).hexdigest()


def player_result(evidence, archive, pid):
    evidence.validate()
    scope = (archive.season, archive.phase)
    require(
        archive.season in SEASONS
        and archive.season != DEFAULT_SEASON
        and evidence.data_through.get(scope) == archive.data_through
    )
    facts = {}
    appearances = []
    for row in evidence.rows:
        if (row["season"], row["season_type"]) == scope:
            facts.setdefault(row["game_id"], {})[row["player_id"]] = row
            if row["player_id"] == pid:
                appearances.append((row["game_date"], row["game_id"]))
    membership = []
    for gid, players in facts.items():
        for player, r in players.items():
            counts = [r.get(k) for k in ("fga", "fgm", "fg3a", "fg3m")]
            require(all(type(v) in (int, float) and v == int(v) for v in counts))
            membership.append(
                (gid, r["game_date"], player, r["team_abbr"], *map(int, counts))
            )
    require(_membership_digest(tuple(membership)) == archive.membership_sha256)
    games = {g.game_id: g for g in archive.games}
    require(
        set(games) == set(facts)
        and len(games) == len(archive.games)
        and all(
            games[gid].game_date == str(row["game_date"])
            for gid, players in facts.items()
            for row in players.values()
        )
        and len(appearances) >= 10
    )
    chosen = sorted(appearances, reverse=True)[:10]
    makes = attempts = 0
    for day, gid in chosen:
        game = games.get(gid)
        require(game is not None and game.game_date == day)
        totals = {p: [0, 0, 0, 0] for p in facts[gid]}
        seen = set()
        for shot in game.shots:
            require(
                shot.event_id not in seen
                and shot.player_id in totals
                and facts[gid][shot.player_id]["team_abbr"] == shot.team
            )
            seen.add(shot.event_id)
            require(
                (shot.points == 2) == (shot.zone == "two")
                and (shot.period <= 4 or shot.clock_ms <= 300000)
            )
            line = totals[shot.player_id]
            line[0] += 1
            line[1] += int(shot.made)
            if shot.points == 3:
                line[2] += 1
                line[3] += int(shot.made)
            if shot.player_id == pid and shot.zone in ("left_corner", "right_corner"):
                attempts += 1
                makes += int(shot.made)
        for player, line in totals.items():
            require(
                line
                == [facts[gid][player].get(k) for k in ("fga", "fgm", "fg3a", "fg3m")]
            )
    value = makes / attempts if attempts else None
    return dict(
        status="ok" if attempts else "unavailable",
        reason=None if attempts else "zero_attempts",
        player_id=pid,
        game_ids=[g for _, g in chosen],
        observed_games=10,
        valid_games=10,
        data_through=archive.data_through,
        season=scope[0],
        phase=scope[1],
        release_id=evidence.snapshot_id,
        numerator=makes,
        denominator=attempts,
        value=value,
        display=f"{100 * value:.1f}%" if value is not None else None,
    )


def query(season, phase, loader, *, pid=None, name=None):
    if not _query_slot.acquire(blocking=False):
        raise SemanticError("shot_archive_busy", "Shot query busy. Try again shortly.")
    try:
        selection = _selection()
        archive = _read_archive(*selection)
        result = _compute(season, phase, loader, archive, pid, name)
        require(_selection() == selection)
        return {**result, "event_release": selection[1]}
    except SemanticError:
        raise
    except (KeyError, OSError, ValueError, TypeError) as exc:
        raise SemanticError(
            "unsupported_coverage", "Approved shot archive unavailable"
        ) from exc
    finally:
        _query_slot.release()


def _compute(season, phase, loader, archive, pid, name):
    require(
        (season, phase) == (archive.season, archive.phase)
        and season in SEASONS
        and season != DEFAULT_SEASON
    )
    evidence = loader()
    if name:
        resolved = resolve_entity(
            name,
            [
                r
                for r in evidence.rows
                if (r["season"], r["season_type"]) == (season, phase)
            ],
        )
        if resolved["status"] != "ok":
            raise SemanticError(
                "clarification_required", "Specify one full player name"
            )
        pid = resolved["matches"][0]["player_id"]
    return player_result(evidence, archive, pid)


def ask(question, warehouse, conversation_id):
    match = re.fullmatch(
        r"(?:show |what (?:is|was) )?(.+?)(?:['’]s)? corner[ -](?:three|3) (?:percentage|%) (?:in|over) (?:the )?last 10 appearances (?:in|during) (?:the )?(20\d\d-\d\d) (regular season|playoffs)[?.]?",
        question,
        re.I,
    )
    try:
        if not match or warehouse is None:
            raise SemanticError(
                "unsupported_scope",
                "Specify a player, last 10 appearances, season and phase",
            )
        name, season, phase = match.groups()
        result = query(
            season, phase.title(), lambda: warehouse.load([season])[1], name=name
        )
        text = f"{name}, {season} {phase}, last ten appearances through {result['data_through']}. "
        text += (
            f"Corner threes {result['numerator']} of {result['denominator']} ({result['display']})."
            if result["display"]
            else "No corner attempts. Percentage unavailable."
        )
        return answer_payload(
            text,
            status=result["status"],
            shot_evidence=result,
            conversation_id=conversation_id,
        )
    except SemanticError as error:
        return answer_payload(
            str(error), status=error.code, conversation_id=conversation_id
        )
