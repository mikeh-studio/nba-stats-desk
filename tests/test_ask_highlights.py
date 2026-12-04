"""The Ask homepage "This week" strip and the trimmed navigation."""

from __future__ import annotations

from typing import Any

from app.ask_highlights import build_ask_highlights, trending_cards
from app.main import STATIC_VERSION, app, get_repository
from fastapi.testclient import TestClient


def _item(player_id: int, name: str, surge_rank: int | None, **values: Any) -> dict:
    previous = {
        "pts": 20.0,
        "reb": 5.0,
        "ast": 4.0,
        "fg3m": 2.0,
        "stl": 1.0,
        "blk": 0.5,
    }
    current = {**previous, **values}
    return {
        "player_id": player_id,
        "player_name": name,
        "team_abbr": "TST",
        "current": {
            "values": current,
            "start_date": "2026-11-20",
            "end_date": "2026-11-27",
        },
        "previous": {"values": previous},
        "production_delta": 6.0,
        "surge_rank": surge_rank,
    }


TRENDING = {
    "state": "ready",
    "period": "four_games",
    "season_type": "Regular Season",
    "data_through": "2026-11-29",
    "items": [
        _item(1, "Points Riser", 2, pts=26.2),
        _item(2, "Glass Riser", 1, pts=21.0, reb=9.0),
        _item(3, "Not Surging", None, pts=40.0),
        _item(4, "Third Riser", 3, ast=6.0),
        _item(5, "Fourth Riser", 4, pts=30.0),
    ],
}


def test_trending_cards_take_top_three_surges_with_weighted_headline_stat():
    cards = trending_cards(TRENDING)

    assert [card["player_name"] for card in cards] == [
        "Glass Riser",
        "Points Riser",
        "Third Riser",
    ]
    # +4 REB outranks +1 PTS once rebounds are weighted.
    assert cards[0]["headline"] == "+4.0 REB"
    assert cards[1]["headline"] == "+6.2 PTS"
    assert cards[0]["detail"] == "Last 4 games vs previous 4"
    # The drafted question reuses the card's team-game dates and phase.
    assert cards[0]["question"] == (
        "Tell me how Glass Riser performed from 2026-11-20 to 2026-11-27"
        " in the regular season"
    )
    assert cards[0]["headshot_url"].endswith("/2.png")
    assert trending_cards({"state": "empty", "items": []}) == []
    assert trending_cards(None) == []


def test_highlights_show_one_row_of_three_with_role_change_as_backfill():
    role = {
        "player_id": 9,
        "player_name": "Role Mover",
        "team_abbr": "MOV",
        "archetype_label": "Secondary Creator - Playmaking",
    }
    full = build_ask_highlights(TRENDING, role)
    assert full["state"] == "ready"
    assert full["data_through"] == "2026-11-29"
    assert [item["kind"] for item in full["items"]] == ["trending"] * 3

    two_trending = {**TRENDING, "items": TRENDING["items"][:2]}
    payload = build_ask_highlights(two_trending, role)
    assert [item["kind"] for item in payload["items"]] == [
        "trending",
        "trending",
        "role_change",
    ]
    last = payload["items"][-1]
    assert last["kind"] == "role_change"
    assert last["note"] == "Now plays like a Secondary Creator"
    assert last["href"] == "/comps?player=9"
    duplicate = build_ask_highlights(two_trending, {**role, "player_id": 2})
    assert [item["kind"] for item in duplicate["items"]] == ["trending"] * 2
    assert build_ask_highlights(None, None) == {
        "state": "empty",
        "data_through": None,
        "items": [],
    }


class _Repo:
    def __init__(self, *, trending_error: bool = False, shift_error: bool = False):
        self.trending_error = trending_error
        self.shift_error = shift_error
        self.trending_calls = 0

    def get_what_changed(self, **kwargs):
        self.trending_calls += 1
        if self.trending_error:
            raise RuntimeError("warehouse down")
        assert kwargs == {
            "period": "four_games",
            "season_type": "Regular Season",
            "as_of": None,
        }
        return TRENDING

    def get_similarity_role_shifts(self, *, limit: int = 1):
        if self.shift_error:
            raise RuntimeError("table missing")
        return [{"player_id": 9, "player_name": "Role Mover", "archetype_label": ""}]


def _client(repo: _Repo) -> TestClient:
    app.dependency_overrides.clear()
    app.dependency_overrides[get_repository] = lambda: repo
    return TestClient(app)


def test_highlights_endpoint_combines_sources_and_tolerates_failures():
    try:
        full = _client(_Repo()).get("/api/ask/highlights")
        trending_only = _client(_Repo(shift_error=True)).get("/api/ask/highlights")
        role_only = _client(_Repo(trending_error=True)).get("/api/ask/highlights")
    finally:
        app.dependency_overrides.clear()

    assert full.status_code == 200
    assert "max-age=300" in full.headers["cache-control"]
    assert [item["kind"] for item in full.json()["items"]] == ["trending"] * 3
    assert len(trending_only.json()["items"]) == 3
    assert [item["kind"] for item in role_only.json()["items"]] == ["role_change"]


def test_ask_page_puts_composer_above_three_suggestions_and_highlights():
    try:
        page = _client(_Repo()).get("/ask")
    finally:
        app.dependency_overrides.clear()

    assert "data-ask-highlights" in page.text
    assert f"/static/ask_highlights.js?v={STATIC_VERSION}" in page.text
    text = page.text
    composer = text.index("data-ask-composer")
    starters = text.index("data-ask-starters")
    assert composer < starters < text.index("data-ask-highlights")
    examples = text[starters : text.index("data-ask-highlights")]
    assert examples.count('class="ask-example"') == 3
    assert text.count("ask-highlight-skeleton") == 3


def test_highlights_share_the_trending_cache_with_what_changed():
    repo = _Repo()
    try:
        client = _client(repo)
        client.get("/api/what-changed")
        client.get("/api/ask/highlights")
        client.get("/api/ask/highlights")
    finally:
        app.dependency_overrides.clear()

    assert repo.trending_calls == 1


def test_published_highlights_recheck_authority_on_cache_hit(monkeypatch):
    from types import SimpleNamespace

    from app.seasons import DEFAULT_SEASON

    repo = _Repo(shift_error=True)
    published = SimpleNamespace(
        publication_id="pub_fixture",
        season=DEFAULT_SEASON,
        phase="Regular Season",
        evidence=SimpleNamespace(complete=True, cohort_complete=True, rows=[]),
    )
    repo.ask_publication_source = lambda _: published
    monkeypatch.setattr(
        "app.what_changed.build_what_changed", lambda rows, injury: TRENDING
    )
    try:
        client = _client(repo)
        first = client.get("/api/ask/highlights")
        assert len(first.json()["items"]) == 3
        assert first.headers["cache-control"] == "no-store"

        def revoked(_):
            raise ValueError("Source revoked")

        repo.ask_publication_source = revoked
        assert client.get("/api/ask/highlights").json()["items"] == []
        assert repo.trending_calls == 0
    finally:
        app.dependency_overrides.clear()
