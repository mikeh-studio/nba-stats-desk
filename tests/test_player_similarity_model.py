from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dags"))

import player_similarity_model as model

# Label rules read the weekly style features; these fixtures were written with
# the earlier box-score names, so translate them (keeping the strongest signal).
LEGACY_TO_STYLE = {
    "season_avg_pts": "style_pts_per75",
    "recent_pts": "style_pts_per75",
    "season_avg_fga": "style_fga_per75",
    "season_avg_ast": "style_ast_per75",
    "recent_ast": "style_ast_per75",
    "team_ast_contribution_rate": "style_ast_share",
    "team_fga_contribution_rate": "style_usage_share",
    "team_points_contribution_rate": "style_usage_share",
    "team_offense_contribution_rate": "style_usage_share",
    "recent_points_share_of_team": "style_usage_share",
    "recent_points_share_of_game": "style_usage_share",
    "season_fg3a_rate": "style_fg3a_rate",
    "season_avg_fg3m": "style_fg3a_rate",
    "recent_fg3m": "style_fg3a_rate",
    "season_avg_reb": "style_dreb_per75",
    "recent_reb": "style_dreb_per75",
    "team_reb_contribution_rate": "style_dreb_per75",
    "season_avg_blk": "style_blk_per75",
    "recent_blk": "style_blk_per75",
    "team_blk_contribution_rate": "style_blk_per75",
    "season_avg_stl": "style_stl_per75",
    "recent_stl": "style_stl_per75",
    "team_stl_contribution_rate": "style_stl_per75",
    "team_defense_contribution_rate": "style_stl_per75",
}


def _style(values: dict) -> dict:
    translated: dict = {}
    for name, value in values.items():
        target = LEGACY_TO_STYLE.get(name, name)
        if target in translated and isinstance(value, (int, float)):
            translated[target] = max(translated[target], value)
        else:
            translated[target] = value
    return translated


def _feature_row(
    player_id: int,
    player_name: str,
    *,
    pts: float,
    fga: float,
    ts_pct: float,
    fg3a_rate: float,
    fta_rate: float,
    ast: float,
    reb: float,
    stl: float,
    blk: float,
    usage: float,
    height_inches: float = 78,
    weight_lbs: float = 210,
    wingspan_inches: float = 80,
    season_exp: float = 4,
    team_abbr: str = "TST",
    team_offense_rank: int = 99,
    team_defense_rank: int = 99,
    team_points_share: float | None = None,
    team_fga_share: float | None = None,
    team_ast_share: float | None = None,
    team_offense_share: float | None = None,
    team_defense_share: float | None = None,
    second_half_pts_delta: float = 0.0,
    second_half_min_delta: float = 0.0,
    second_half_ts_delta: float = 0.0,
) -> dict:
    row = {
        "season": "2025-26",
        "as_of_date": "2026-02-11",
        "player_id": player_id,
        "player_name": player_name,
        "team_abbr": team_abbr,
        "position": "G",
        "games_sampled": 24,
        "sample_status": "ready",
        "team_offense_contribution_rank": team_offense_rank,
        "team_defense_contribution_rank": team_defense_rank,
    }
    row.update({feature_name: 0.0 for feature_name in model.SIMILARITY_FEATURE_COLUMNS})
    row.update(
        {
            "season_avg_pts": pts,
            "season_avg_fga": fga,
            "season_fg_pct": ts_pct - 0.05,
            "season_ts_pct": ts_pct,
            "season_fg3a_rate": fg3a_rate,
            "season_fta_rate": fta_rate,
            "shot_rim_rate": max(fta_rate, 0.05),
            "shot_paint_non_ra_rate": 0.12,
            "shot_midrange_rate": 0.18,
            "shot_corner3_rate": fg3a_rate / 3,
            "shot_above_break3_rate": fg3a_rate,
            "shot_rim_fg_pct": min(ts_pct + 0.08, 0.85),
            "shot_corner3_fg_pct": 0.38,
            "season_ast_to_tov": max(ast / 2.0, 0.1),
            "team_points_contribution_rate": team_points_share
            if team_points_share is not None
            else usage,
            "team_fga_contribution_rate": team_fga_share
            if team_fga_share is not None
            else min(fga / 90.0, 0.45),
            "team_ast_contribution_rate": team_ast_share
            if team_ast_share is not None
            else min(ast / 28.0, 0.45),
            "team_tov_contribution_rate": min(max(ast / 3.0, 0.4) / 15.0, 0.45),
            "team_offense_contribution_rate": team_offense_share
            if team_offense_share is not None
            else usage,
            "team_reb_contribution_rate": min(reb / 45.0, 0.45),
            "team_stl_contribution_rate": min(stl / 9.0, 0.45),
            "team_blk_contribution_rate": min(blk / 7.0, 0.45),
            "team_defense_contribution_rate": team_defense_share
            if team_defense_share is not None
            else min((reb / 45.0 + stl / 9.0 + blk / 7.0) / 3.0, 0.45),
            "season_avg_reb": reb,
            "season_avg_ast": ast,
            "season_avg_stl": stl,
            "season_avg_blk": blk,
            "season_avg_fg3m": fg3a_rate * 4,
            "season_avg_tov": max(ast / 3.0, 0.4),
            "season_avg_min": 30 + usage * 10,
            "height_inches": height_inches,
            "weight_lbs": weight_lbs,
            "wingspan_inches": wingspan_inches,
            "season_exp": season_exp,
            "recent_pts": pts + 1,
            "recent_reb": reb,
            "recent_ast": ast,
            "recent_stl": stl,
            "recent_blk": blk,
            "recent_fg3m": fg3a_rate * 4,
            "recent_tov": max(ast / 3.0, 0.4),
            "recent_min": 31 + usage * 10,
            "recent_points_share_of_team": usage,
            "recent_points_share_of_game": usage / 2,
            "minutes_delta_vs_season": 0.2,
            "second_half_pts_delta": second_half_pts_delta,
            "second_half_min_delta": second_half_min_delta,
            "second_half_ts_delta": second_half_ts_delta,
        }
    )
    # Weekly style profile (per 75 possessions) used by the current model.
    row.update(
        {
            "style_games": 24,
            "style_minutes_total": 24 * (30 + usage * 10),
            "shot_location_fga": fga * 24,
            "style_pts_per75": pts * 1.1,
            "style_fga_per75": fga * 1.1,
            "style_fta_per75": fga * fta_rate * 1.1,
            "style_usage_share": team_fga_share
            if team_fga_share is not None
            else usage,
            "style_fg3a_rate": fg3a_rate,
            "style_ast_per75": ast * 1.1,
            "style_ast_share": team_ast_share
            if team_ast_share is not None
            else min(ast / 28.0, 0.45),
            "style_tov_per75": max(ast / 3.0, 0.4) * 1.1,
            "style_oreb_per75": reb * 0.25,
            "style_dreb_per75": reb * 0.75,
            "style_blk_per75": blk * 1.1,
            "style_stl_per75": stl * 1.1,
            "style_pf_per75": 2.5,
            "style_minutes_per_game": 30 + usage * 10,
        }
    )
    return row


def _training_frame() -> pd.DataFrame:
    return pd.DataFrame(
        [
            _feature_row(
                1,
                "Creator A",
                pts=29,
                fga=21,
                ts_pct=0.61,
                fg3a_rate=0.38,
                fta_rate=0.34,
                ast=8,
                reb=4,
                stl=1.1,
                blk=0.3,
                usage=0.32,
            ),
            _feature_row(
                2,
                "Creator B",
                pts=27,
                fga=20,
                ts_pct=0.59,
                fg3a_rate=0.35,
                fta_rate=0.31,
                ast=7,
                reb=4,
                stl=0.9,
                blk=0.2,
                usage=0.30,
            ),
            _feature_row(
                3,
                "Wing A",
                pts=15,
                fga=11,
                ts_pct=0.58,
                fg3a_rate=0.58,
                fta_rate=0.12,
                ast=2,
                reb=5,
                stl=1.4,
                blk=0.7,
                usage=0.17,
            ),
            _feature_row(
                4,
                "Wing B",
                pts=13,
                fga=10,
                ts_pct=0.57,
                fg3a_rate=0.55,
                fta_rate=0.10,
                ast=2,
                reb=6,
                stl=1.3,
                blk=0.8,
                usage=0.16,
            ),
            _feature_row(
                5,
                "Big A",
                pts=14,
                fga=9,
                ts_pct=0.66,
                fg3a_rate=0.04,
                fta_rate=0.45,
                ast=1,
                reb=11,
                stl=0.5,
                blk=2.1,
                usage=0.18,
                height_inches=83,
                weight_lbs=245,
                wingspan_inches=88,
            ),
            _feature_row(
                6,
                "Big B",
                pts=12,
                fga=8,
                ts_pct=0.64,
                fg3a_rate=0.03,
                fta_rate=0.42,
                ast=1,
                reb=10,
                stl=0.4,
                blk=2.0,
                usage=0.16,
                height_inches=84,
                weight_lbs=250,
                wingspan_inches=89,
            ),
        ]
    )


def test_train_player_similarity_model_returns_diagnostics_and_new_style_features():
    result = model.train_player_similarity_model(_training_frame(), cluster_count=3)

    assert result.diagnostics["model_version"] == model.MODEL_VERSION
    assert result.diagnostics["effective_clusters"] == 3
    assert result.diagnostics["candidate_cluster_counts"] == [3]
    assert (
        result.diagnostics["vector_normalization"] == model.MODEL_VECTOR_NORMALIZATION
    )
    assert result.diagnostics["feature_scaler"] == model.FEATURE_SCALER
    assert result.diagnostics["kmeans_n_init"] == model.KMEANS_N_INIT
    features = result.diagnostics["feature_columns"]
    # Style features describe how a player plays, not how well or how lately.
    for expected in (
        "style_pts_per75",
        "style_fg3a_rate",
        "shot_rim_rate",
        "height_inches",
        "wingspan_inches",
    ):
        assert expected in features
    for excluded in (
        "season_ts_pct",
        "season_fg_pct",
        "shot_rim_fg_pct",
        "recent_pts",
        "second_half_pts_delta",
        "season_exp",
    ):
        assert excluded not in features
    assert result.diagnostics["feature_weighting"] == "family_weighted"
    assert result.features["player_id"].tolist() == [1, 2, 3, 4, 5, 6]
    assert "norm_style_pts_per75" in result.features.columns
    assert "norm_style_fg3a_rate" in result.features.columns
    assert "norm_shot_rim_rate" in result.features.columns
    assert "norm_height_inches" in result.features.columns
    assert "norm_wingspan_inches" in result.features.columns
    assert "team_offense_contribution_rank" in result.features.columns
    assert "team_defense_contribution_rank" in result.archetypes.columns
    assert result.features["top_traits"].str.len().gt(0).all()
    assert set(
        result.archetypes["archetype_label"].str.split(" - ", n=1).str[0]
    ).issubset(model.BASE_ARCHETYPE_LABELS)


def test_cluster_evaluation_gives_no_silhouette_credit_to_all_noise_labels():
    values = np.array([[0.0, 0.1], [0.1, 0.0], [5.0, 5.0]])
    evaluation = model._evaluate_cluster_labels(values, np.array([-1, -1, -1]))

    assert evaluation["score"] == 0.0
    assert evaluation["silhouette_normalized"] == 0.0
    assert evaluation["coverage_score"] == 0.0
    assert evaluation["unclassified_player_count"] == 3


def test_train_player_similarity_model_enforces_cluster_floor_when_supported():
    training_rows = []
    for index in range(12):
        training_rows.append(
            _feature_row(
                100 + index,
                f"Player {index}",
                pts=8 + index * 1.7,
                fga=6 + index * 1.2,
                ts_pct=0.50 + (index % 6) * 0.025,
                fg3a_rate=0.05 + (index % 5) * 0.12,
                fta_rate=0.08 + (index % 4) * 0.08,
                ast=1 + (index % 7) * 0.9,
                reb=2 + (index % 6) * 1.4,
                stl=0.2 + (index % 4) * 0.25,
                blk=0.1 + (index % 5) * 0.35,
                usage=0.08 + (index % 8) * 0.025,
                height_inches=72 + index,
                weight_lbs=180 + index * 6,
                wingspan_inches=74 + index,
                season_exp=index % 10,
                second_half_pts_delta=(index % 5) - 2,
                second_half_min_delta=(index % 7) - 3,
                second_half_ts_delta=((index % 5) - 2) * 0.015,
            )
        )

    result = model.train_player_similarity_model(
        pd.DataFrame(training_rows),
        cluster_count=4,
    )

    assert result.diagnostics["candidate_cluster_counts"] == [
        model.MINIMUM_ARCHETYPE_CLUSTERS
    ]
    assert result.diagnostics["effective_clusters"] == model.MINIMUM_ARCHETYPE_CLUSTERS
    assert result.features["archetype_id"].nunique() == model.MINIMUM_ARCHETYPE_CLUSTERS


def test_label_cluster_requires_team_offensive_context_for_primary_creator():
    label = model._label_cluster(
        _style(
            {
                "season_avg_pts": 0.8,
                "season_avg_fga": 0.8,
                "season_avg_ast": 0.8,
                "recent_points_share_of_team": 0.2,
                "team_points_contribution_rate": 0.1,
                "team_fga_contribution_rate": 0.1,
                "team_ast_contribution_rate": 0.1,
                "team_offense_contribution_rate": 0.1,
                "season_ast_to_tov": 0.2,
                "season_fta_rate": 0.2,
            }
        )
    )

    assert label != "Primary Creator"


def test_label_cluster_uses_team_offensive_ownership_for_primary_creator():
    label = model._label_cluster(
        _style(
            {
                "season_avg_pts": 0.8,
                "season_avg_fga": 0.7,
                "season_avg_ast": 0.8,
                "recent_points_share_of_team": 0.6,
                "team_points_contribution_rate": 0.75,
                "team_fga_contribution_rate": 0.7,
                "team_ast_contribution_rate": 0.8,
                "team_offense_contribution_rate": 0.85,
                "season_ast_to_tov": 0.2,
            }
        )
    )

    assert label == "Primary Creator"


def test_primary_creator_label_is_limited_to_top_team_offensive_hub():
    training_frame = _training_frame()
    contribution_updates = {
        1: {
            "team_offense_contribution_rank": 1,
            "team_points_contribution_rate": 0.29,
            "team_fga_contribution_rate": 0.27,
            "team_ast_contribution_rate": 0.34,
            "team_offense_contribution_rate": 0.30,
        },
        2: {
            "team_offense_contribution_rank": 2,
            "team_points_contribution_rate": 0.27,
            "team_fga_contribution_rate": 0.25,
            "team_ast_contribution_rate": 0.30,
            "team_offense_contribution_rate": 0.27,
        },
    }
    for player_id, updates in contribution_updates.items():
        mask = training_frame["player_id"] == player_id
        for column, value in updates.items():
            training_frame.loc[mask, column] = value

    result = model.train_player_similarity_model(training_frame, cluster_count=3)
    primary_creators = result.features[
        result.features["archetype_label"].str.startswith("Primary Creator")
    ]

    assert primary_creators["player_id"].tolist() == [1]
    assert primary_creators["team_offense_contribution_rank"].tolist() == [1]


def test_train_player_similarity_model_is_deterministic_after_input_shuffle():
    training_frame = _training_frame()
    shuffled_frame = training_frame.sample(frac=1, random_state=99)

    first = model.train_player_similarity_model(
        training_frame, cluster_count=3
    ).features
    second = model.train_player_similarity_model(
        shuffled_frame, cluster_count=3
    ).features

    compare_columns = [
        "player_id",
        "archetype_id",
        "archetype_label",
        "top_traits",
        "norm_style_pts_per75",
        "norm_style_fg3a_rate",
        "norm_style_usage_share",
        "proj_x",
        "proj_y",
        "proj_z",
    ]
    pd.testing.assert_frame_equal(
        first[compare_columns].reset_index(drop=True),
        second[compare_columns].reset_index(drop=True),
        check_dtype=False,
    )


def test_label_cluster_prefers_interior_profile_before_scoring_guard():
    label = model._label_cluster(
        _style(
            {
                "season_avg_pts": 0.8,
                "season_avg_fga": 0.7,
                "season_avg_fg3m": -0.3,
                "season_fg3a_rate": -0.4,
                "season_fta_rate": 0.2,
                "season_ts_pct": 0.1,
                "season_avg_reb": 1.1,
                "season_avg_ast": -0.2,
                "season_avg_stl": 0.0,
                "season_avg_blk": 1.2,
                "recent_points_share_of_team": 0.6,
                "season_ast_to_tov": -0.1,
            }
        )
    )

    assert label == "Interior Big"


def test_label_cluster_uses_physical_size_as_interior_context():
    label = model._label_cluster(
        _style(
            {
                "season_avg_pts": 0.0,
                "season_avg_fga": 0.0,
                "season_avg_fg3m": -0.4,
                "season_fg3a_rate": -0.5,
                "season_fta_rate": 0.0,
                "season_ts_pct": 0.0,
                "season_avg_reb": 0.1,
                "season_avg_ast": -0.2,
                "season_avg_stl": 0.0,
                "season_avg_blk": 0.2,
                "height_inches": 1.5,
                "weight_lbs": 1.2,
                "wingspan_inches": 1.4,
                "recent_points_share_of_team": 0.0,
                "season_ast_to_tov": -0.1,
            }
        )
    )

    assert label == "Interior Big"


def test_player_base_archetype_blocks_stretch_big_for_point_guard_profile():
    label = model._player_base_archetype_label(
        cluster_base_label="Stretch Big",
        normalized_values=_style(
            {
                "season_avg_pts": 0.35,
                "season_avg_fga": 0.32,
                "season_avg_ast": 0.62,
                "recent_ast": 0.60,
                "team_ast_contribution_rate": 0.52,
                "team_offense_contribution_rate": 0.24,
                "season_avg_fg3m": 0.34,
                "season_fg3a_rate": 0.31,
                "season_avg_reb": 0.72,
                "season_avg_blk": 0.41,
                "height_inches": 1.0,
                "weight_lbs": 0.45,
                "wingspan_inches": 1.0,
            }
        ),
        raw_values={
            "position": "PG",
            "height_inches": 78,
            "weight_lbs": 215,
            "wingspan_inches": 82,
        },
    )

    assert label == "Secondary Creator"


def test_player_base_archetype_allows_stretch_big_for_center_profile():
    label = model._player_base_archetype_label(
        cluster_base_label="Stretch Big",
        normalized_values=_style(
            {
                "season_avg_fg3m": 0.30,
                "season_fg3a_rate": 0.35,
                "season_avg_reb": 0.82,
                "season_avg_blk": 0.74,
                "height_inches": 1.2,
                "weight_lbs": 1.1,
                "wingspan_inches": 1.2,
            }
        ),
        raw_values={
            "position": "C",
            "height_inches": 83,
            "weight_lbs": 245,
            "wingspan_inches": 88,
        },
    )

    assert label == "Stretch Big"


def test_player_base_archetype_splits_non_big_forward_from_stretch_big():
    label = model._player_base_archetype_label(
        cluster_base_label="Stretch Big",
        normalized_values=_style(
            {
                "season_avg_fg3m": 0.45,
                "season_fg3a_rate": 0.42,
                "shot_corner3_rate": 0.34,
                "shot_above_break3_rate": 0.44,
                "season_avg_reb": 0.66,
                "season_avg_blk": 0.35,
                "height_inches": 0.8,
                "weight_lbs": 0.5,
                "wingspan_inches": 0.75,
            }
        ),
        raw_values={
            "position": "F",
            "height_inches": 79,
            "weight_lbs": 220,
            "wingspan_inches": 82,
        },
    )

    assert label == "Stretch Forward"


def test_player_base_archetype_blocks_scoring_guard_for_center_profile():
    label = model._player_base_archetype_label(
        cluster_base_label="Scoring Guard",
        normalized_values=_style(
            {
                "season_avg_pts": 0.78,
                "season_avg_fga": 0.74,
                "season_avg_ast": 0.12,
                "season_avg_fg3m": 0.36,
                "season_fg3a_rate": 0.34,
                "season_avg_reb": 0.68,
                "season_avg_blk": 0.61,
                "height_inches": 1.2,
                "weight_lbs": 1.1,
                "wingspan_inches": 1.2,
            }
        ),
        raw_values={
            "position": "C",
            "height_inches": 83,
            "weight_lbs": 245,
            "wingspan_inches": 88,
        },
    )

    assert label == "Stretch Big"


def test_similarity_output_validation_rejects_position_ineligible_assignments():
    rows = [
        {
            "season": "2025-26",
            "as_of_date": "2026-02-11",
            "player_id": 1642277,
            "player_name": "Dylan Harper",
            "team_abbr": "SAS",
            "position": "PG",
            "height_inches": 78,
            "weight_lbs": 215,
            "wingspan_inches": 82,
            "archetype_id": "cluster_big",
            "archetype_label": "Stretch Big - Rebounding",
        }
    ]
    center_rows = [
        {
            "season": "2025-26",
            "as_of_date": "2026-02-11",
            "player_id": 99,
            "player_name": "Test Center",
            "team_abbr": "TST",
            "position": "C",
            "height_inches": 83,
            "weight_lbs": 245,
            "wingspan_inches": 88,
            "archetype_id": "cluster_guard",
            "archetype_label": "Scoring Guard - Shot Volume",
        }
    ]

    with pytest.raises(ValueError, match="Archetype labels require eligible position"):
        model._validate_similarity_output_frames(
            pd.DataFrame(rows),
            pd.DataFrame(center_rows),
        )


def test_label_cluster_splits_shooting_fallback_from_connector_wing():
    label = model._label_cluster(
        _style(
            {
                "season_avg_pts": 0.1,
                "season_avg_fga": 0.1,
                "season_avg_ast": 0.0,
                "season_avg_stl": 0.0,
                "season_avg_reb": 0.0,
                "season_avg_blk": 0.0,
                "season_avg_fg3m": 0.42,
                "season_fg3a_rate": 0.38,
                "shot_corner3_rate": 0.35,
                "shot_above_break3_rate": 0.44,
                "team_offense_contribution_rate": 0.05,
                "team_defense_contribution_rate": 0.0,
            }
        )
    )

    assert label == "Spacing Wing"


def test_label_cluster_splits_secondary_creator_from_connector_wing():
    label = model._label_cluster(
        _style(
            {
                "season_avg_pts": 0.1,
                "season_avg_fga": 0.1,
                "season_avg_ast": 0.48,
                "recent_ast": 0.44,
                "team_ast_contribution_rate": 0.36,
                "team_offense_contribution_rate": 0.22,
                "season_avg_fg3m": 0.0,
                "season_fg3a_rate": 0.0,
                "season_avg_stl": 0.0,
                "season_avg_reb": 0.0,
                "season_avg_blk": 0.0,
            }
        )
    )

    assert label == "Secondary Creator"


def test_hdbscan_noise_players_are_split_into_emerging_profiles():
    rows = []
    for player_id, player_name, signals in [
        (
            10,
            "Outlier Shooter",
            {"style_fg3a_rate": 1.1, "shot_above_break3_rate": 0.9},
        ),
        (
            11,
            "Outlier Creator",
            {"style_ast_per75": 1.0, "style_ast_share": 0.8},
        ),
    ]:
        row = {
            "season": "2025-26",
            "player_id": player_id,
            "player_name": player_name,
        }
        for feature_name in model.SIMILARITY_FEATURE_COLUMNS:
            row[feature_name] = 0.0
            row[f"norm_{feature_name}"] = 0.0
        for feature_name, value in signals.items():
            row[feature_name] = value
            row[f"norm_{feature_name}"] = value
        rows.append(row)

    assignments = model._build_model_assignment_results(
        pd.DataFrame(rows),
        labels=np.array([-1, -1]),
        confidences=[0.0, 0.0],
        model_key="hdbscan",
    )

    assert [item["base_archetype_label"] for item in assignments] == [
        "Emerging Shooter",
        "Emerging Creator",
    ]
    assert len({item["archetype_id"] for item in assignments}) == 2
    assert all("outlier profile" in item["archetype_summary"] for item in assignments)


def test_player_base_archetype_refines_broad_cluster_families():
    label = model._player_base_archetype_label(
        cluster_base_label="Utility Forward",
        normalized_values=_style(
            {
                "season_avg_pts": 0.0,
                "season_avg_fga": 0.0,
                "season_avg_ast": 0.62,
                "recent_ast": 0.58,
                "team_ast_contribution_rate": 0.54,
                "team_offense_contribution_rate": 0.24,
                "season_avg_fg3m": 0.0,
                "season_fg3a_rate": 0.0,
                "season_avg_stl": 0.0,
                "season_avg_reb": 0.0,
                "season_avg_blk": 0.0,
            }
        ),
        raw_values={},
    )

    assert label == "Secondary Creator"


def test_training_rejects_feature_input_built_before_the_weekly_style_model() -> None:
    frame = _training_frame()
    legacy = frame.drop(columns=list(model.STYLE_INPUT_COLUMNS))

    with pytest.raises(ValueError, match="no weekly style values"):
        model.train_player_similarity_model(legacy, cluster_count=3)


def test_training_rejects_feature_input_whose_style_columns_are_all_empty() -> None:
    frame = _training_frame()
    for column in model.STYLE_INPUT_COLUMNS:
        frame[column] = None

    with pytest.raises(ValueError, match="no weekly style values"):
        model.train_player_similarity_model(frame, cluster_count=3)


def test_top_neighbor_ids_never_include_the_player_in_a_small_cohort() -> None:
    values = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 2.0]])

    neighbors = model._top_neighbor_ids(values, [1, 2, 3], limit=5)

    assert neighbors == [[2, 3], [1, 3], [1, 2]]


def test_train_player_similarity_model_emits_projection_columns() -> None:
    result = model.train_player_similarity_model(_training_frame(), cluster_count=3)

    for column in model.PROJECTION_COLUMNS:
        assert column in result.features.columns
        assert result.features[column].notna().all()

    assert result.diagnostics["projection_method"] == model.PROJECTION_METHOD
    variance = result.diagnostics["projection_explained_variance"]
    assert len(variance) == model.PROJECTION_COMPONENTS
    assert all(0.0 <= value <= 1.0 for value in variance)


def test_train_player_similarity_model_projection_is_deterministic() -> None:
    first = model.train_player_similarity_model(_training_frame(), cluster_count=3)
    second = model.train_player_similarity_model(_training_frame(), cluster_count=3)

    columns = list(model.PROJECTION_COLUMNS)
    assert first.features[columns].equals(second.features[columns])


def test_train_player_similarity_model_emits_axis_drivers() -> None:
    result = model.train_player_similarity_model(_training_frame(), cluster_count=3)

    raw = result.features["projection_axes"].iloc[0]
    axes = json.loads(raw)
    assert [axis["key"] for axis in axes] == list(model.PROJECTION_COLUMNS)
    # Every populated component reports a variance share and human-readable
    # driving features (mapped from the model's trait labels).
    assert all(0.0 <= axis["variance"] <= 1.0 for axis in axes)
    assert axes[0]["drivers"], "first component should have driving features"
    assert all(isinstance(name, str) for name in axes[0]["drivers"])
    assert result.diagnostics["projection_axes"] == axes


def test_nullable_warehouse_profile_fields_do_not_crash_similarity():
    frame = _training_frame()
    for column in ("height_inches", "weight_lbs", "wingspan_inches", "season_exp"):
        frame[column] = frame[column].astype("Float64")
        frame.loc[0, column] = pd.NA
    frame.loc[0, "position"] = pd.NA
    result = model.build_player_similarity_outputs(frame)
    assert len(result["features"]) == len(frame)
    assert (
        model._optional_numeric_value({"height_inches": pd.NA}, "height_inches") is None
    )


def test_compact_archetype_validation_uses_matching_feature_measurements():
    features = pd.DataFrame(
        [
            dict(
                season="2025-26",
                player_id=1,
                player_name="Example Forward",
                position="F",
                height_inches=83,
                weight_lbs=240,
                wingspan_inches=86,
                archetype_label="Stretch Big - Shooting",
            )
        ]
    )
    compact = features.drop(columns=["height_inches", "weight_lbs", "wingspan_inches"])
    model._validate_similarity_output_frames(features, compact)
    compact.loc[0, "position"] = "PG"
    with pytest.raises(ValueError, match="eligible position"):
        model._validate_similarity_output_frames(features, compact)


def _weekly_frame() -> pd.DataFrame:
    frame = _training_frame()
    frame["similarity_cutoff_date"] = "2026-11-30"
    frame["similarity_previous_cutoff_date"] = "2026-11-23"
    frame["similarity_data_through_date"] = "2026-11-29"
    frame["similarity_refresh_weeks"] = 1
    frame["prev_style_games"] = 20
    frame["prev_style_minutes_total"] = frame["style_minutes_total"] * 0.8
    for name in model.PREVIOUS_SNAPSHOT_FEATURES:
        frame[f"prev_{name}"] = frame[name]
    # Creator A became a spot-up shooter since last week.
    creator = frame["player_id"] == 1
    frame.loc[creator, "prev_style_ast_per75"] = 2.0
    frame.loc[creator, "prev_style_ast_share"] = 0.08
    return frame


def _evaluation(result: model.SimilarityTrainingResult) -> dict:
    return json.loads(result.features.iloc[0]["model_evaluation_json"])


def test_family_weights_balance_families_regardless_of_feature_count():
    totals: dict[str, float] = {}
    for name, weight in model.SIMILARITY_FEATURE_WEIGHTS.items():
        family = model.SIMILARITY_FEATURE_FAMILIES[name]
        totals[family] = totals.get(family, 0.0) + weight**2
    for family, total in totals.items():
        assert total == pytest.approx(model.SIMILARITY_FAMILY_WEIGHTS[family], rel=1e-4)
    assert set(model.SIMILARITY_LENSES["overall"]) == set(
        model.SIMILARITY_FAMILY_WEIGHTS
    )


def test_projection_orientation_is_pinned_so_largest_loading_is_positive():
    rng = np.random.default_rng(3)
    values = rng.normal(size=(40, len(model.SIMILARITY_FEATURE_COLUMNS)))
    projection = model._project_similarity_vectors(values)
    flipped = model._project_similarity_vectors(values * 1.0)
    for row in projection.components:
        assert row[int(np.argmax(np.abs(row)))] > 0
    np.testing.assert_allclose(projection.coords, flipped.coords)
    axis = projection.axes[0]
    assert axis["positive_pole"] and axis["negative_pole"]
    assert {item["family"] for item in projection.compass} <= set(
        model.SIMILARITY_FAMILY_WEIGHTS
    )
    assert max(item["strength"] for item in projection.compass) == 1.0


def test_weekly_run_metadata_reports_cutoff_and_next_update():
    result = model.train_player_similarity_model(
        _weekly_frame(), cluster_count=3, trained_at_utc="2026-12-01T12:00:00+00:00"
    )
    run = _evaluation(result)["model_run"]

    assert run == {
        "model_version": model.MODEL_VERSION,
        "feature_set_version": model.FEATURE_SET_VERSION,
        "trained_at_utc": "2026-12-01T12:00:00+00:00",
        "cadence": "weekly",
        "refresh_weeks": 1,
        "cutoff_date": "2026-11-30",
        "data_through_date": "2026-11-29",
        "previous_cutoff_date": "2026-11-23",
        "next_update_date": "2026-12-07",
        "player_count": 6,
        "has_previous_snapshot": True,
    }
    assert result.diagnostics["model_run"] == run


def test_run_metadata_without_weekly_columns_falls_back_to_pipeline_cadence():
    result = model.train_player_similarity_model(_training_frame(), cluster_count=3)
    run = _evaluation(result)["model_run"]

    assert run["cadence"] == "per_pipeline_run"
    assert run["next_update_date"] is None
    assert run["has_previous_snapshot"] is False
    history = json.loads(result.features.iloc[0]["model_results_json"])["history"]
    assert history["previous_projection"] is None
    assert history["role_shift"] is None


def test_previous_snapshot_places_last_week_on_this_week_map():
    result = model.train_player_similarity_model(_weekly_frame(), cluster_count=3)
    histories = {
        int(row["player_id"]): json.loads(row["model_results_json"])["history"]
        for _, row in result.features.iterrows()
    }

    shifted = histories[1]
    assert len(shifted["previous_projection"]) == 3
    steady = [histories[player_id]["role_shift"] for player_id in (2, 3, 4, 5, 6)]
    # Steady players move only from last week's smaller (more shrunk) sample.
    assert shifted["role_shift"] > 4 * max(steady)
    assert len(shifted["neighbor_ids"]) == model.NEIGHBOR_HISTORY_LIMIT
    assert 1 not in shifted["neighbor_ids"]
    assert shifted["previous_neighbor_ids"]


def test_archetype_blend_shares_are_ranked_and_bounded():
    result = model.train_player_similarity_model(_weekly_frame(), cluster_count=3)
    for _, row in result.features.iterrows():
        for assignment in json.loads(row["model_results_json"])["models"]:
            blend = assignment["archetype_blend"]
            shares = [item["share"] for item in blend]
            assert shares == sorted(shares, reverse=True)
            assert sum(shares) <= 1.0 + 1e-6
            assert all(share >= 0.08 for share in shares)
            if blend and assignment["model_key"] != "hdbscan":
                assert blend[0]["label"] == assignment["base_archetype_label"]


def test_evaluation_includes_projection_quality_and_group_explanations():
    result = model.train_player_similarity_model(_weekly_frame(), cluster_count=3)
    evaluation = _evaluation(result)

    quality = evaluation["projection"]["quality"]
    assert quality["neighbors"] == 2
    assert 0.0 <= quality["trustworthiness"] <= 1.0
    assert 0.0 <= quality["neighbor_overlap"] <= 1.0
    groups = evaluation["groups"][evaluation["recommended_model_key"]]
    assert sum(group["player_count"] for group in groups) == 6
    for group in groups:
        for item in group["defining"]:
            assert item["low"] <= item["high"]
            assert item["direction"] in {"high", "low"}
            assert item["feature"] in model.SIMILARITY_FEATURE_COLUMNS


def test_small_samples_shrink_toward_league_median():
    frame = pd.DataFrame(
        {
            "style_pts_per75": [10.0, 20.0, 40.0],
            "style_minutes_total": [3000.0, 3000.0, 30.0],
        }
    )
    shrunk = model._shrink_toward_median(frame)

    assert shrunk.loc[0, "style_pts_per75"] == pytest.approx(
        (3000 * 10 + 300 * 20) / 3300
    )
    # 30 minutes of a 40-point pace mostly reverts to the 20-point median.
    assert shrunk.loc[2, "style_pts_per75"] == pytest.approx((30 * 40 + 300 * 20) / 330)


def test_train_preserves_raw_features_and_group_iqrs_while_normalizing_shrunk_values():
    frame = _training_frame()
    low_sample = _feature_row(
        7,
        "Low Sample Scorer",
        pts=36,
        fga=25,
        ts_pct=0.60,
        fg3a_rate=0.40,
        fta_rate=0.35,
        ast=8,
        reb=4,
        stl=1.1,
        blk=0.3,
        usage=0.33,
    )
    low_sample["style_minutes_total"] = 30.0
    low_sample["style_pts_per75"] = 45.0
    frame = pd.concat([frame, pd.DataFrame([low_sample])], ignore_index=True)

    result = model.train_player_similarity_model(frame, cluster_count=3)
    raw_exported = result.features.loc[
        result.features["player_id"] == 7, "style_pts_per75"
    ].iloc[0]
    assert raw_exported == pytest.approx(45.0)

    shrunk_frame = model._shrink_toward_median(
        frame.sort_values(["season", "player_id"]).reset_index(drop=True)
    )
    shrunk_pts = shrunk_frame["style_pts_per75"]
    expected_norm = (shrunk_pts.iloc[-1] - shrunk_pts.mean()) / shrunk_pts.std(ddof=0)
    actual_norm = result.features.loc[
        result.features["player_id"] == 7, "norm_style_pts_per75"
    ].iloc[0]
    assert actual_norm == pytest.approx(expected_norm, abs=1e-5)

    evaluation = _evaluation(result)
    for group in evaluation["groups"][evaluation["recommended_model_key"]]:
        for defining in group["defining"]:
            feature = defining["feature"]
            group_raw = result.features.loc[
                result.features["archetype_label"].str.split(" - ", n=1).str[0]
                == group["label"],
                feature,
            ]
            assert defining["low"] == pytest.approx(
                float(group_raw.quantile(0.25)), abs=1e-4
            )
            assert defining["high"] == pytest.approx(
                float(group_raw.quantile(0.75)), abs=1e-4
            )


def test_archetype_blends_use_modal_cluster_label_over_first_row_outlier(monkeypatch):
    rows = [
        {
            **_feature_row(
                1,
                "Guarded PG First",
                pts=14,
                fga=9,
                ts_pct=0.65,
                fg3a_rate=0.04,
                fta_rate=0.45,
                ast=1,
                reb=11,
                stl=0.5,
                blk=2.1,
                usage=0.18,
                height_inches=83,
                weight_lbs=245,
                wingspan_inches=88,
            ),
            "position": "PG",
        },
        *[
            {
                **_feature_row(
                    pid,
                    f"Center {pid}",
                    pts=14,
                    fga=9,
                    ts_pct=0.65,
                    fg3a_rate=0.04,
                    fta_rate=0.45,
                    ast=1,
                    reb=11,
                    stl=0.5,
                    blk=2.1,
                    usage=0.18,
                    height_inches=83,
                    weight_lbs=245,
                    wingspan_inches=88,
                ),
                "position": "C",
            }
            for pid in (2, 3, 4)
        ],
        *[
            _feature_row(
                pid,
                f"Creator {pid}",
                pts=27,
                fga=20,
                ts_pct=0.59,
                fg3a_rate=0.38,
                fta_rate=0.31,
                ast=7,
                reb=4,
                stl=0.9,
                blk=0.2,
                usage=0.30,
                height_inches=76,
                weight_lbs=195,
                wingspan_inches=78,
            )
            for pid in (5, 6, 7)
        ],
    ]
    frame = pd.DataFrame(rows)

    real_fit = model._fit_similarity_model_candidates

    def forced_candidates(model_values, *, effective_clusters):
        candidates = real_fit(model_values, effective_clusters=effective_clusters)
        # Cluster 0 has row 0 (PG-guarded) + rows 1..3 (Centers -> modal Interior Big);
        # Cluster 1 has rows 4..6 (Creators).
        forced_labels = np.array([0, 0, 0, 0, 1, 1, 1])
        for payload in candidates.values():
            payload["labels"] = forced_labels.copy()
            payload["confidence"] = [0.9] * len(forced_labels)
        return candidates

    monkeypatch.setattr(model, "_fit_similarity_model_candidates", forced_candidates)
    result = model.train_player_similarity_model(frame, cluster_count=2)

    creator_row = result.features.loc[result.features["player_id"] == 5].iloc[0]
    first_assignment = json.loads(creator_row["model_results_json"])["models"][0]
    first_row_guarded_label = json.loads(
        result.features.loc[result.features["player_id"] == 1].iloc[0][
            "model_results_json"
        ]
    )["models"][0]["base_archetype_label"]
    modal_label = json.loads(
        result.features.loc[result.features["player_id"] == 2].iloc[0][
            "model_results_json"
        ]
    )["models"][0]["base_archetype_label"]
    assert first_row_guarded_label != modal_label
    blend_labels = {item["label"] for item in first_assignment["archetype_blend"]}
    assert first_row_guarded_label not in blend_labels
