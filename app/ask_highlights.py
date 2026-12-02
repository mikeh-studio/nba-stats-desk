"""The small "This week" strip on the Ask homepage.

It replaces the retired Performance and Trending pages with a few cards:
players trending up over their last four team games (from the Trending
payload) and the biggest weekly role change (from the Comps model). Each card
carries a ready-made Ask question.
"""

from __future__ import annotations

from typing import Any

from app.repository._helpers import build_headshot_url, build_player_initials

TRENDING_LIMIT = 3
HIGHLIGHT_LIMIT = 3
# Per-unit weights so a +1.5 rebound jump can outrank a +2 point bump when
# choosing each card's headline stat.
HEADLINE_STATS: tuple[tuple[str, str, float], ...] = (
    ("pts", "PTS", 1.0),
    ("reb", "REB", 1.6),
    ("ast", "AST", 1.8),
    ("fg3m", "3PM", 2.5),
    ("stl", "STL", 3.0),
    ("blk", "BLK", 3.0),
)


def _number(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _headline_stat(item: dict[str, Any]) -> tuple[str, float] | None:
    current = (item.get("current") or {}).get("values") or {}
    previous = (item.get("previous") or {}).get("values") or {}
    best: tuple[float, str, float] | None = None
    for key, label, weight in HEADLINE_STATS:
        now, before = _number(current.get(key)), _number(previous.get(key))
        if now is None or before is None or now <= before:
            continue
        delta = now - before
        if best is None or delta * weight > best[0]:
            best = (delta * weight, label, delta)
    return (best[1], best[2]) if best else None


def _person(player_id: Any, name: Any, team: Any) -> dict[str, Any]:
    return {
        "player_id": player_id,
        "player_name": name,
        "team_abbr": team,
        "headshot_url": build_headshot_url(player_id),
        "player_initials": build_player_initials(name),
    }


def _trending_question(name: str, item: dict[str, Any], payload: dict[str, Any]) -> str:
    """Ask about the same team-game dates and phase the card was computed on.

    The card compares the team's last four games, which a player who missed a
    game did not all play; "his last four games" would select different games.
    """
    window = item.get("current") or {}
    start, end = window.get("start_date"), window.get("end_date")
    phase = "playoffs" if payload.get("season_type") == "Playoffs" else "regular season"
    if start and end:
        return f"Tell me how {name} performed from {start} to {end} in the {phase}"
    return f"Tell me how {name} has been performing over the last four games"


def trending_cards(payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Top surging players: production up versus their previous window."""
    if not payload or payload.get("state") != "ready":
        return []
    surging = sorted(
        (item for item in payload.get("items") or [] if item.get("surge_rank")),
        key=lambda item: item["surge_rank"],
    )[:TRENDING_LIMIT]
    window = (
        "Last 4 games vs previous 4"
        if payload.get("period") == "four_games"
        else "This week vs last week"
    )
    cards = []
    for item in surging:
        stat = _headline_stat(item)
        name = item.get("player_name") or "Player"
        delta = _number(item.get("production_delta"))
        cards.append(
            {
                "kind": "trending",
                **_person(item.get("player_id"), name, item.get("team_abbr")),
                "headline": f"+{stat[1]:.1f} {stat[0]}" if stat else "Trending up",
                "detail": window,
                "note": f"Production +{delta:.1f}" if delta is not None else None,
                "question": _trending_question(name, item, payload),
                "href": f"/players/{item.get('player_id')}",
            }
        )
    return cards


def role_change_card(shift: dict[str, Any] | None) -> dict[str, Any] | None:
    if not shift or shift.get("player_id") is None:
        return None
    name = shift.get("player_name") or "Player"
    label = str(shift.get("archetype_label") or "").split(" - ", 1)[0].strip()
    return {
        "kind": "role_change",
        **_person(shift.get("player_id"), name, shift.get("team_abbr")),
        "headline": "Biggest style shift",
        "detail": "Biggest style shift since last update",
        "note": f"Now plays like a {label}" if label else None,
        "question": f"Find players similar to {name}",
        "href": f"/comps?player={shift.get('player_id')}",
    }


def build_ask_highlights(
    trending: dict[str, Any] | None,
    role_shift: dict[str, Any] | None,
) -> dict[str, Any]:
    # One row of three: trending players first; the weekly role change fills
    # a slot only when fewer than three players are trending.
    cards = trending_cards(trending)
    role = role_change_card(role_shift)
    if (
        role is not None
        and len(cards) < HIGHLIGHT_LIMIT
        and role["player_id"] not in {card["player_id"] for card in cards}
    ):
        cards.append(role)
    return {
        "state": "ready" if cards else "empty",
        "data_through": (trending or {}).get("data_through"),
        "items": cards,
    }
