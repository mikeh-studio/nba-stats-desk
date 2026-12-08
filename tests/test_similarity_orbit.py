"""Serving the weekly similarity model: map metadata, Comp Orbit and parity."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from app.config import Settings
from app.main import app, get_repository
from app.repository import BigQueryWarehouseRepository
from app.repository import _constants as constants
from app.repository._similarity_math import (
    LEGACY_FEATURE_SET,
    STYLE_FEATURE_SET,
    detect_feature_set,
    family_breakdown,
    orbit_position,
    rank_neighbors,
)
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dags"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import player_similarity_model as model  # noqa: E402
from test_player_similarity_model import _weekly_frame  # noqa: E402


def _published_rows() -> list[dict[str, Any]]:
    result = model.train_player_similarity_model(
        _weekly_frame(), cluster_count=3, trained_at_utc="2026-12-01T12:00:00+00:00"
    )
    return json.loads(result.features.to_json(orient="records", date_format="iso"))


def _repository(rows: list[dict[str, Any]], monkeypatch) -> BigQueryWarehouseRepository:
    repo = BigQueryWarehouseRepository(
        Settings(
            season="2025-26",
            project_id="local-project",
            gold_dataset="nba_gold",
            metadata_dataset="nba_metadata",
            freshness_threshold_hours=36,
            max_search_results=12,
        ),
        client=object(),
    )

    def fake_query(sql: str, params: list[Any]) -> list[dict[str, Any]]:
        values = {param.name: param.value for param in params}
        if "model_evaluation_json IS NOT NULL" in sql:
            return [{"model_evaluation_json": rows[0]["model_evaluation_json"]}]
        if "projection_axes IS NOT NULL" in sql:
            return [{"projection_axes": rows[0]["projection_axes"]}]
        if "player_id = @player_id" in sql:
            return [row for row in rows if row["player_id"] == values["player_id"]][:1]
        assert "EXCEPT (model_evaluation_json)" in sql
        return [
            {k: v for k, v in row.items() if k != "model_evaluation_json"}
            for row in rows
        ]

    monkeypatch.setattr(repo, "_query", fake_query)
    return repo


def test_app_constants_mirror_the_model_feature_contract():
    assert constants.SIMILARITY_FEATURE_COLUMNS == model.SIMILARITY_FEATURE_COLUMNS
    assert constants.SIMILARITY_FEATURE_WEIGHTS == model.SIMILARITY_FEATURE_WEIGHTS
    assert constants.SIMILARITY_FEATURE_FAMILIES == model.SIMILARITY_FEATURE_FAMILIES
    assert constants.SIMILARITY_FAMILY_LABELS == model.SIMILARITY_FAMILY_LABELS
    assert constants.SIMILARITY_LENSES == model.SIMILARITY_LENSES
    for name, label in model.SIMILARITY_TRAIT_LABELS.items():
        assert constants.SIMILARITY_TRAIT_LABELS[name] == label


def test_feature_set_detection_falls_back_for_rows_from_the_previous_model():
    assert detect_feature_set([{"norm_style_pts_per75": 0.4}]) is STYLE_FEATURE_SET
    assert detect_feature_set([{"norm_season_avg_pts": 0.4}]) is LEGACY_FEATURE_SET


def test_full_legacy_row_is_detected_despite_columns_shared_with_style_model():
    # Size and shot-location columns exist in both models; only style_* is new.
    legacy_row = {f"norm_{name}": 0.3 for name in LEGACY_FEATURE_SET.columns}
    assert detect_feature_set([legacy_row]) is LEGACY_FEATURE_SET


def test_similarity_map_reports_weekly_run_quality_and_role_shifts(monkeypatch):
    repo = _repository(_published_rows(), monkeypatch)

    payload = repo.get_similarity_map()

    assert payload["model_run"]["cadence"] == "weekly"
    assert payload["model_run"]["data_through_date"] == "2026-11-29"
    assert payload["model_run"]["next_update_date"] == "2026-12-07"
    assert payload["projection"]["quality"]["neighbor_overlap"] is not None
    assert payload["projection"]["compass"]
    assert payload["axes"][0]["positive_pole"]
    shifts = payload["role_shifts"]
    assert shifts[0]["player_id"] == 1
    assert [item["role_shift"] for item in shifts] == sorted(
        (item["role_shift"] for item in shifts), reverse=True
    )
    first = next(player for player in payload["players"] if player["player_id"] == 1)
    assert first["history"]["previous"] is not None
    assert first["model_assignments"][0]["archetype_blend"]
    recommended = payload["model_evaluation"]["recommended_model_key"]
    assert payload["groups"][recommended]
    assert {lens["key"] for lens in payload["lenses"]} == set(
        constants.SIMILARITY_LENSES
    )


def test_comp_orbit_places_closest_comp_nearest_with_family_breakdown(monkeypatch):
    repo = _repository(_published_rows(), monkeypatch)

    orbit = repo.get_similarity_orbit(3, limit=5)

    assert orbit["state"] == "fresh"
    assert orbit["anchor"]["player_name"] == "Wing A"
    neighbors = orbit["neighbors"]
    assert neighbors[0]["player_name"] == "Wing B"
    scores = [item["similarity_score"] for item in neighbors]
    assert scores == sorted(scores, reverse=True)
    radii = [
        sum(value**2 for value in item["position"].values()) ** 0.5
        for item in neighbors
    ]
    assert radii[0] == pytest.approx(1.0, abs=1e-3)
    assert radii[-1] == pytest.approx(3.0, abs=1e-3)
    families = {entry["family"] for entry in neighbors[0]["breakdown"]}
    assert families == set(constants.SIMILARITY_FAMILY_WEIGHTS)
    assert all(0 < entry["match"] <= 1 for entry in neighbors[0]["breakdown"])
    assert orbit["is_legacy_profile"] is False


def test_prepared_profile_matches_follow_orbit_and_refresh_by_model(monkeypatch):
    from app.serving.control_cache import ControlCache

    rows = _published_rows()
    repo = _repository(rows, monkeypatch)
    expected_by_id = {
        pid: repo.get_similarity_orbit(pid, limit=3)["neighbors"] for pid in (1, 2)
    }
    version = [1]
    reads = []

    def read(**_):
        reads.append(version[0])
        return [{**row, "player_id": str(row["player_id"])} for row in rows]

    repo._profile_model_check = ControlCache(0)
    monkeypatch.setattr(repo, "_profile_model_version", lambda: version[0])
    monkeypatch.setattr(repo, "_read_season_similarity_rows", read)
    for pid in (1, 2):
        expected = expected_by_id[pid]
        prepared = repo.get_profile_matches(pid)["neighbors"]
        assert [r["player_id"] for r in prepared] == [r["player_id"] for r in expected]
        assert prepared[0]["shared_traits"] == expected[0]["shared_traits"]
    assert reads == [1]
    version[0] = 2
    repo.get_profile_matches(1)
    assert reads[-1] == 2


def test_changed_model_is_retried_after_a_racing_refresh(monkeypatch):
    rows = _published_rows()
    repo = _repository(rows, monkeypatch)
    versions = iter(["first", "changed", "changed", "changed"])
    monkeypatch.setattr(repo, "_profile_model_version", lambda: next(versions))
    monkeypatch.setattr(repo, "_read_season_similarity_rows", lambda **_: rows)
    with pytest.raises(ValueError, match="changed during preparation"):
        repo.get_profile_matches(1)
    assert repo.get_profile_matches(1)["neighbors"]


def test_profile_matches_clears_cached_version_when_table_disappears_mid_preparation(
    monkeypatch,
):
    from google.api_core.exceptions import NotFound

    rows = _published_rows()
    repo = _repository(rows, monkeypatch)
    calls = 0

    def version():
        nonlocal calls
        calls += 1
        if calls == 1:
            return "v1"
        raise NotFound("similarity table removed")

    monkeypatch.setattr(repo, "_profile_model_version", version)
    monkeypatch.setattr(repo, "_read_season_similarity_rows", lambda **_: rows)

    assert repo.get_profile_matches(1) == {"player_id": 1, "neighbors": []}
    assert "version" not in repo._profile_model_check.entries
    assert repo.get_profile_matches(1) == {"player_id": 1, "neighbors": []}
    assert calls == 3


def test_comp_orbit_lens_rescoring_and_weekly_churn(monkeypatch):
    repo = _repository(_published_rows(), monkeypatch)

    overall = repo.get_similarity_orbit(1, limit=5)
    size = repo.get_similarity_orbit(1, lens="size", limit=5)
    unknown = repo.get_similarity_orbit(1, lens="vibes", limit=5)

    assert size["lens"] == "size"
    assert unknown["lens"] == "overall"
    assert [n["player_id"] for n in size["neighbors"]] != [
        n["player_id"] for n in overall["neighbors"]
    ] or [n["similarity_score"] for n in size["neighbors"]] != [
        n["similarity_score"] for n in overall["neighbors"]
    ]
    # Creator A's role changed this week, so the comp set churned.
    assert overall["has_history"] is True
    assert size["has_history"] is False
    flagged = [n for n in overall["neighbors"] if n["is_new_this_week"]]
    assert len(flagged) == len(overall["dropped"])


def test_comp_orbit_unavailable_and_insufficient_states(monkeypatch):
    rows = _published_rows()
    repo = _repository(rows, monkeypatch)
    assert repo.get_similarity_orbit(999)["state"] == "unavailable"

    thin = dict(rows[0], player_id=77, sample_status="insufficient_sample")
    repo = _repository([*rows, thin], monkeypatch)
    monkeypatch.setattr(repo, "_fetch_season_similarity_rows", lambda: rows)
    monkeypatch.setattr(repo, "_fetch_similarity_anchor", lambda player_id: thin)
    assert repo.get_similarity_orbit(77)["state"] == "insufficient_sample"


def test_legacy_rows_still_rank_neighbors_without_breakdowns(monkeypatch):
    legacy = []
    for player_id, values in ((1, (1.0, 0.0)), (2, (0.9, 0.1)), (3, (-1.0, 0.5))):
        legacy.append(
            {
                "player_id": player_id,
                "player_name": f"Legacy {player_id}",
                "team_abbr": "TST",
                "sample_status": "ready",
                "archetype_label": "Role Scorer",
                "norm_season_avg_pts": values[0],
                "norm_season_avg_reb": values[1],
            }
        )
    repo = _repository(legacy, monkeypatch)

    orbit = repo.get_similarity_orbit(1, lens="size")

    assert orbit["is_legacy_profile"] is True
    assert [n["player_id"] for n in orbit["neighbors"]] == [2, 3]
    assert orbit["neighbors"][0]["breakdown"] == []
    # The requested lens is not applied to legacy rows, so it is not reported.
    assert orbit["lens"] == "overall"
    assert orbit["axes"] == []


def test_orbit_position_uses_difference_direction_and_score_radius():
    breakdown = [
        {"family": "creation", "difference": 1.0},
        {"family": "scoring_load", "difference": 0.0},
        {"family": "shot_diet", "difference": 0.0},
        {"family": "interior", "difference": 0.0},
        {"family": "size", "difference": 0.0},
    ]
    near = orbit_position(breakdown, 0.8, best_score=0.8, worst_score=0.5)
    far = orbit_position(breakdown, 0.5, best_score=0.8, worst_score=0.5)

    assert near == {"x": 1.0, "y": 0.0, "z": 0.0}
    assert far == {"x": 3.0, "y": 0.0, "z": 0.0}


def test_family_breakdown_describes_direction_of_difference():
    anchor = {"norm_style_ast_per75": 0.0, "norm_style_ast_share": 0.0}
    candidate = {"norm_style_ast_per75": 1.5, "norm_style_ast_share": 1.1}

    creation = next(
        item
        for item in family_breakdown(anchor, candidate, STYLE_FEATURE_SET)
        if item["family"] == "creation"
    )

    assert creation["difference"] > 1
    assert creation["note"] == "Much more creation"


def test_orbit_route_validates_lens_and_forwards_arguments():
    calls: list[tuple[int, str, int]] = []

    class OrbitRepository:
        def get_similarity_orbit(self, player_id, *, lens="overall", limit=18):
            calls.append((player_id, lens, limit))
            return {"state": "fresh", "player_id": player_id, "lens": lens}

    app.dependency_overrides.clear()
    app.dependency_overrides[get_repository] = lambda: OrbitRepository()
    try:
        client = TestClient(app)
        ok = client.get("/api/similarity-map/orbit/12?lens=creation&limit=9")
        bad = client.get("/api/similarity-map/orbit/12?lens=vibes")
        too_many = client.get("/api/similarity-map/orbit/12?limit=99")
    finally:
        app.dependency_overrides.clear()

    assert ok.status_code == 200
    assert ok.json()["lens"] == "creation"
    assert calls == [(12, "creation", 9)]
    assert bad.status_code == 422
    assert too_many.status_code == 422


def test_family_breakdown_and_size_lens_preserve_magnitude():
    anchor = {
        "player_id": 1,
        "player_name": "Anchor",
        "sample_status": "ready",
        "norm_style_minutes_per_game": 0.01,
        "norm_height_inches": 0.5,
        "norm_weight_lbs": 0.5,
        "norm_wingspan_inches": 0.5,
    }
    near = {
        "player_id": 2,
        "player_name": "Near",
        "sample_status": "ready",
        "norm_style_minutes_per_game": -0.01,
        "norm_height_inches": 0.6,
        "norm_weight_lbs": 0.4,
        "norm_wingspan_inches": 0.5,
    }
    far = {
        "player_id": 3,
        "player_name": "Proportional Giant",
        "sample_status": "ready",
        "norm_style_minutes_per_game": 3.0,
        "norm_height_inches": 2.5,
        "norm_weight_lbs": 2.5,
        "norm_wingspan_inches": 2.5,
    }

    near_role = next(
        item
        for item in family_breakdown(anchor, near, STYLE_FEATURE_SET)
        if item["family"] == "role"
    )
    far_role = next(
        item
        for item in family_breakdown(anchor, far, STYLE_FEATURE_SET)
        if item["family"] == "role"
    )
    assert near_role["match"] > 0.9
    assert far_role["match"] < 0.3

    ranked = rank_neighbors(
        anchor, [far, near], STYLE_FEATURE_SET, limit=2, lens="size"
    )
    assert [row["player_id"] for row, _ in ranked] == [2, 3]
    assert ranked[0][1] > ranked[1][1]


def test_comp_orbit_small_limit_does_not_falsely_drop_previous_top_comps(monkeypatch):
    repo = _repository(_published_rows(), monkeypatch)

    full = repo.get_similarity_orbit(1, limit=5)
    limited = repo.get_similarity_orbit(1, limit=2)

    assert full["has_history"] is True
    assert limited["has_history"] is True
    assert len(limited["neighbors"]) == 2
    assert limited["dropped"] == full["dropped"] == []


def test_role_shift_lists_exclude_zero_movement(monkeypatch):
    players = [
        {
            "player_id": 1,
            "player_name": "Unchanged",
            "team_abbr": "TST",
            "headshot_url": "",
            "player_initials": "UN",
            "archetype_label": "Wing",
            "history": {"role_shift": 0.0},
        },
        {
            "player_id": 2,
            "player_name": "Null Shift",
            "team_abbr": "TST",
            "headshot_url": "",
            "player_initials": "NS",
            "archetype_label": "Wing",
            "history": {"role_shift": None},
        },
        {
            "player_id": 3,
            "player_name": "Shifted",
            "team_abbr": "TST",
            "headshot_url": "",
            "player_initials": "SH",
            "archetype_label": "Wing",
            "history": {"role_shift": 0.42},
        },
    ]
    shifts = BigQueryWarehouseRepository._largest_role_shifts(players)
    assert [item["player_id"] for item in shifts] == [3]

    repo = _repository(_published_rows(), monkeypatch)
    seen_sql: list[str] = []

    def fake_shift_query(sql: str, params: list[Any]) -> list[dict[str, Any]]:
        seen_sql.append(sql)
        return [
            {
                "player_id": 1,
                "player_name": "Unchanged",
                "team_abbr": "TST",
                "archetype_label": "Spacing Wing",
                "role_shift": 0.0,
            },
            {
                "player_id": 2,
                "player_name": "Shifted",
                "team_abbr": "TST",
                "archetype_label": "Spacing Wing",
                "role_shift": 0.35,
            },
        ]

    monkeypatch.setattr(repo, "_query", fake_shift_query)
    api_shifts = repo.get_similarity_role_shifts(limit=5)
    assert (
        "SAFE_CAST(JSON_VALUE(model_results_json, '$.history.role_shift') AS FLOAT64) > 0"
        in seen_sql[0]
    )
    assert [item["player_id"] for item in api_shifts] == [2]


def test_legacy_orbit_positions_distribute_across_distinct_directions(monkeypatch):
    legacy = []
    for player_id, values in (
        (1, (1.0, 0.0)),
        (2, (0.9, 0.1)),
        (3, (0.5, 0.5)),
        (4, (-1.0, 0.5)),
    ):
        legacy.append(
            {
                "player_id": player_id,
                "player_name": f"Legacy {player_id}",
                "team_abbr": "TST",
                "sample_status": "ready",
                "archetype_label": "Role Scorer",
                "norm_season_avg_pts": values[0],
                "norm_season_avg_reb": values[1],
            }
        )
    repo = _repository(legacy, monkeypatch)

    orbit = repo.get_similarity_orbit(1)

    directions = []
    for item in orbit["neighbors"]:
        pos = item["position"]
        radius = (pos["x"] ** 2 + pos["y"] ** 2 + pos["z"] ** 2) ** 0.5
        directions.append(
            (
                round(pos["x"] / radius, 4),
                round(pos["y"] / radius, 4),
                round(pos["z"] / radius, 4),
            )
        )
    assert len(set(directions)) == len(orbit["neighbors"])
    assert any(direction != (0.0, 0.0, 1.0) for direction in directions)
