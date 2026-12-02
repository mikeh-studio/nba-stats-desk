"""Public baseline player similarity model.

This module intentionally keeps only a reference implementation for the public
repo. It preserves the BigQuery output contract while leaving tuned feature
weights, thresholds, evaluation reports, and experimental model logic for a
private model package.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

import pandas as pd

MODEL_VERSION = "public_similarity_style_v2"
FEATURE_SET_VERSION = "style_per75_family_weighted_v1"
RANDOM_STATE = 42
MINIMUM_ARCHETYPE_CLUSTERS = 8
KMEANS_N_INIT = 10
FEATURE_SCALER = "standard"
MODEL_VECTOR_NORMALIZATION = "l2_family_weighted"
BASELINE_MODEL_KEY = "kmeans"
SIMILARITY_MODEL_LABELS = {
    "kmeans": "KMeans baseline",
    "gmm": "Gaussian mixture",
    "agglomerative": "Hierarchy",
    "hdbscan": "Density scan",
}
SIMILARITY_MODEL_DESCRIPTIONS = {
    "kmeans": "Fast, deterministic baseline that forces every player into a role.",
    "gmm": "Soft clustering for hybrid player profiles.",
    "agglomerative": "Hierarchy-style grouping that favors explainable role families.",
    "hdbscan": "Density-based grouping that can leave unusual profiles unclassified.",
}

# 3D map projection. PCA is deterministic and reproducible across pipeline runs
# (unlike t-SNE/UMAP), so the published coordinates are stable. The projection
# is an approximate map for navigation; the cosine similarity score stays the
# source of truth for "how similar".
PROJECTION_METHOD = "pca"
PROJECTION_COMPONENTS = 3
PROJECTION_COLUMNS: Tuple[str, ...] = ("proj_x", "proj_y", "proj_z")


@dataclass(frozen=True)
class SimilarityFeatureSpec:
    name: str
    family: str
    weight: float = 1.0
    trait_label: str | None = None


@dataclass(frozen=True)
class SimilarityTrainingResult:
    features: pd.DataFrame
    archetypes: pd.DataFrame
    diagnostics: Dict[str, Any]


SIMILARITY_FEATURE_SPECS: Tuple[SimilarityFeatureSpec, ...] = (
    # Scoring load: how much of the offense a player finishes (per 75 possessions).
    SimilarityFeatureSpec(
        "style_pts_per75", "scoring_load", trait_label="scoring volume"
    ),
    SimilarityFeatureSpec("style_fga_per75", "scoring_load", trait_label="shot volume"),
    SimilarityFeatureSpec(
        "style_fta_per75", "scoring_load", trait_label="free-throw pressure"
    ),
    SimilarityFeatureSpec(
        "style_usage_share", "scoring_load", trait_label="usage share"
    ),
    # Shot diet: where the shots come from, not whether they go in.
    SimilarityFeatureSpec(
        "style_fg3a_rate", "shot_diet", trait_label="three-point diet"
    ),
    SimilarityFeatureSpec("shot_rim_rate", "shot_diet", trait_label="rim shot diet"),
    SimilarityFeatureSpec(
        "shot_paint_non_ra_rate", "shot_diet", trait_label="paint shot diet"
    ),
    SimilarityFeatureSpec(
        "shot_midrange_rate", "shot_diet", trait_label="midrange diet"
    ),
    SimilarityFeatureSpec(
        "shot_corner3_rate", "shot_diet", trait_label="corner-three diet"
    ),
    SimilarityFeatureSpec(
        "shot_above_break3_rate", "shot_diet", trait_label="above-break three diet"
    ),
    # Creation: setting up others and carrying the ball.
    SimilarityFeatureSpec("style_ast_per75", "creation", trait_label="playmaking"),
    SimilarityFeatureSpec("style_ast_share", "creation", trait_label="assist share"),
    SimilarityFeatureSpec("style_tov_per75", "creation", trait_label="creation load"),
    # Interior: glass and rim protection.
    SimilarityFeatureSpec(
        "style_oreb_per75", "interior", trait_label="offensive rebounding"
    ),
    SimilarityFeatureSpec(
        "style_dreb_per75", "interior", trait_label="defensive rebounding"
    ),
    SimilarityFeatureSpec("style_blk_per75", "interior", trait_label="rim protection"),
    # Defensive activity away from the rim.
    SimilarityFeatureSpec(
        "style_stl_per75", "defense_activity", trait_label="steals pressure"
    ),
    SimilarityFeatureSpec(
        "style_pf_per75", "defense_activity", trait_label="foul rate"
    ),
    # Size and role.
    SimilarityFeatureSpec("height_inches", "size", trait_label="height"),
    SimilarityFeatureSpec("weight_lbs", "size", trait_label="frame strength"),
    SimilarityFeatureSpec("wingspan_inches", "size", trait_label="wingspan"),
    SimilarityFeatureSpec("style_minutes_per_game", "role", trait_label="minutes load"),
)

# Each family contributes its weight to a player's squared vector length, no
# matter how many features it has, so six shot-location columns do not outvote
# three creation columns. Per-feature weight = sqrt(family weight / family size).
SIMILARITY_FAMILY_WEIGHTS: Dict[str, float] = {
    "scoring_load": 1.0,
    "shot_diet": 1.0,
    "creation": 1.0,
    "interior": 1.0,
    "defense_activity": 0.6,
    "size": 0.8,
    "role": 0.4,
}
SIMILARITY_FAMILY_LABELS: Dict[str, str] = {
    "scoring_load": "Scoring load",
    "shot_diet": "Shot diet",
    "creation": "Creation",
    "interior": "Interior",
    "defense_activity": "Defensive activity",
    "size": "Size",
    "role": "Role size",
}
# Lenses re-score similarity on a subset of families (Comp Orbit).
SIMILARITY_LENSES: Dict[str, Tuple[str, ...]] = {
    "overall": tuple(SIMILARITY_FAMILY_WEIGHTS),
    "scoring": ("scoring_load", "shot_diet"),
    "creation": ("creation", "role"),
    "interior": ("interior", "defense_activity"),
    "size": ("size",),
}

SIMILARITY_FEATURE_COLUMNS: List[str] = [
    feature.name for feature in SIMILARITY_FEATURE_SPECS
]
SIMILARITY_FEATURE_FAMILIES: Dict[str, str] = {
    feature.name: feature.family for feature in SIMILARITY_FEATURE_SPECS
}


def _family_feature_weights() -> Dict[str, float]:
    import math

    sizes: Dict[str, int] = {}
    for feature in SIMILARITY_FEATURE_SPECS:
        sizes[feature.family] = sizes.get(feature.family, 0) + 1
    return {
        feature.name: round(
            math.sqrt(
                SIMILARITY_FAMILY_WEIGHTS[feature.family] / sizes[feature.family]
            ),
            6,
        )
        for feature in SIMILARITY_FEATURE_SPECS
    }


SIMILARITY_FEATURE_WEIGHTS: Dict[str, float] = _family_feature_weights()
SIMILARITY_TRAIT_LABELS: Dict[str, str] = {
    feature.name: feature.trait_label
    for feature in SIMILARITY_FEATURE_SPECS
    if feature.trait_label is not None
}
SIMILARITY_FEATURE_UNITS: Dict[str, str] = {
    **{name: "per75" for name in SIMILARITY_FEATURE_COLUMNS if name.endswith("_per75")},
    "style_usage_share": "pct",
    "style_ast_share": "pct",
    "style_fg3a_rate": "pct",
    "shot_rim_rate": "pct",
    "shot_paint_non_ra_rate": "pct",
    "shot_midrange_rate": "pct",
    "shot_corner3_rate": "pct",
    "shot_above_break3_rate": "pct",
    "height_inches": "in",
    "weight_lbs": "lbs",
    "wingspan_inches": "in",
    "style_minutes_per_game": "min",
}

# Box-score style features have a previous-cutoff twin (prev_<name>) so one run
# can place last week's profile on this week's map. Shot locations and size come
# from season-level sources and carry forward unchanged.
PREVIOUS_SNAPSHOT_PREFIX = "prev_"
PREVIOUS_SNAPSHOT_FEATURES: Tuple[str, ...] = tuple(
    name for name in SIMILARITY_FEATURE_COLUMNS if name.startswith("style_")
)

# Small samples are pulled toward the league median until a player has enough
# exposure: value' = (n * value + k * median) / (n + k).
SHRINKAGE_EXPOSURE: Dict[str, Tuple[str, float]] = {
    **{
        name: ("style_minutes_total", 300.0)
        for name in SIMILARITY_FEATURE_COLUMNS
        if name.startswith("style_") and name != "style_minutes_per_game"
    },
    **{
        name: ("shot_location_fga", 80.0)
        for name in SIMILARITY_FEATURE_COLUMNS
        if name.startswith("shot_")
    },
}

RUN_METADATA_COLUMNS: Tuple[str, ...] = (
    "similarity_cutoff_date",
    "similarity_previous_cutoff_date",
    "similarity_data_through_date",
    "similarity_refresh_weeks",
)
NEIGHBOR_HISTORY_LIMIT = 5
PROJECTION_QUALITY_NEIGHBORS = 10

BASE_ARCHETYPE_LABELS = {
    "Primary Creator",
    "Scoring Guard",
    "Spacing Guard",
    "Big Guard",
    "Role Scorer",
    "Secondary Creator",
    "Two-Way Wing",
    "Spacing Wing",
    "Defensive Specialist",
    "Connector Wing",
    "Utility Forward",
    "Stretch Forward",
    "Interior Forward",
    "Stretch Big",
    "Interior Big",
    "Emerging Role",
    "Emerging Scorer",
    "Emerging Shooter",
    "Emerging Creator",
    "Emerging Stopper",
    "Emerging Big",
    "Emerging Connector",
}
ALLOWED_ARCHETYPE_LABELS = BASE_ARCHETYPE_LABELS
BROAD_ARCHETYPE_LABELS = {"Connector Wing", "Spacing Wing", "Utility Forward"}
GUARD_ARCHETYPE_LABELS = {"Scoring Guard", "Spacing Guard"}
LARGE_GUARD_ARCHETYPE_LABELS = {"Big Guard"}
WING_ARCHETYPE_LABELS = {"Two-Way Wing", "Spacing Wing", "Connector Wing"}
FORWARD_ARCHETYPE_LABELS = {"Utility Forward", "Stretch Forward", "Interior Forward"}
BIG_ARCHETYPE_LABELS = {"Stretch Big", "Interior Big", "Emerging Big"}

OUTPUT_ID_COLUMNS = [
    "season",
    "as_of_date",
    "player_id",
    "player_name",
    "team_abbr",
    "position",
    "games_sampled",
    "sample_status",
]

TEAM_CONTEXT_COLUMNS = [
    "team_offense_contribution_rank",
    "team_defense_contribution_rank",
]


def _coerce_similarity_feature_frame(feature_df: pd.DataFrame) -> pd.DataFrame:
    """Normalize dtypes for the public similarity baseline."""
    if feature_df.empty:
        return feature_df.copy()

    working = feature_df.copy()
    working["player_id"] = pd.to_numeric(working["player_id"], errors="coerce")
    working = working.dropna(subset=["player_id"]).copy()
    working["player_id"] = working["player_id"].astype(int)
    working["games_sampled"] = (
        pd.to_numeric(working.get("games_sampled"), errors="coerce")
        .fillna(0)
        .astype(int)
    )
    working["season"] = working["season"].fillna("").astype("string")
    working["player_name"] = working["player_name"].fillna("").astype("string")
    working["team_abbr"] = working["team_abbr"].fillna("").astype("string")
    if "position" not in working:
        working["position"] = ""
    if "sample_status" not in working:
        working["sample_status"] = "insufficient_sample"
    if "as_of_date" not in working:
        working["as_of_date"] = pd.NaT
    working["position"] = working["position"].fillna("").astype("string")
    working["sample_status"] = (
        working["sample_status"].fillna("insufficient_sample").astype("string")
    )
    working["as_of_date"] = pd.to_datetime(
        working["as_of_date"], errors="coerce"
    ).dt.date

    for column in SIMILARITY_FEATURE_COLUMNS:
        if column not in working:
            working[column] = pd.NA
        working[column] = pd.to_numeric(working[column], errors="coerce")

    for column in TEAM_CONTEXT_COLUMNS:
        if column not in working:
            working[column] = pd.NA
        working[column] = (
            pd.to_numeric(working[column], errors="coerce").fillna(999).astype(int)
        )

    optional_numeric = [
        *[f"{PREVIOUS_SNAPSHOT_PREFIX}{name}" for name in PREVIOUS_SNAPSHOT_FEATURES],
        "prev_style_games",
        "prev_style_minutes_total",
        *{exposure for exposure, _ in SHRINKAGE_EXPOSURE.values()},
    ]
    for column in dict.fromkeys(optional_numeric):
        if column in working:
            working[column] = pd.to_numeric(working[column], errors="coerce")

    return working


STYLE_INPUT_COLUMNS: Tuple[str, ...] = tuple(
    column for column in SIMILARITY_FEATURE_COLUMNS if column.startswith("style_")
)


def _require_style_inputs(feature_df: pd.DataFrame) -> None:
    """Fail before training when the weekly style inputs were never built.

    A feature-input table with no style values at all predates the weekly
    model (or its build failed); it does not mean players lack observations.
    Zero-filling every style column would publish a new model version trained
    only on size and shot location, so fail and keep the prior publication.
    A single sparse or empty column is still imputed like other features.
    """
    present = [column for column in STYLE_INPUT_COLUMNS if column in feature_df]
    has_values = any(
        pd.to_numeric(feature_df[column], errors="coerce").notna().any()
        for column in present
    )
    if not feature_df.empty and not has_values:
        raise ValueError(
            "Similarity feature input has no weekly style values; "
            "rebuild player_similarity_feature_input before training"
        )


def _prepare_feature_matrix(modeling: pd.DataFrame) -> Tuple[pd.DataFrame, List[str]]:
    feature_matrix = modeling[SIMILARITY_FEATURE_COLUMNS].copy()
    empty_columns = [
        column
        for column in SIMILARITY_FEATURE_COLUMNS
        if feature_matrix[column].isna().all()
    ]
    for column in empty_columns:
        feature_matrix[column] = 0.0
    return feature_matrix, empty_columns


def _rank_similarity_traits(
    values: Dict[str, float],
    *,
    limit: int = 3,
    positive_only: bool = False,
    negative_only: bool = False,
) -> List[str]:
    ranked: List[Tuple[str, float]] = []
    for feature_name, trait_label in SIMILARITY_TRAIT_LABELS.items():
        raw_value = values.get(feature_name)
        if raw_value is None or pd.isna(raw_value) or raw_value == "":
            continue
        score = float(raw_value)
        if positive_only and score <= 0:
            continue
        if negative_only and score >= 0:
            continue
        ranked.append((trait_label, score))

    if negative_only:
        ranked.sort(key=lambda item: item[1])
    elif positive_only:
        ranked.sort(key=lambda item: item[1], reverse=True)
    else:
        ranked.sort(key=lambda item: abs(item[1]), reverse=True)

    return [label for label, _ in ranked[:limit]]


def _feature_signal(values: Dict[str, float], *feature_names: str) -> float:
    scores = []
    for feature_name in feature_names:
        value = values.get(feature_name, 0.0)
        if value is None or (isinstance(value, str) and not value):
            continue
        try:
            if pd.isna(value):
                continue
        except TypeError:
            pass
        scores.append(float(value))
    return max(scores) if scores else 0.0


def _role_signal_scores(values: Dict[str, float]) -> Dict[str, float]:
    scoring = _feature_signal(
        values,
        "style_pts_per75",
        "style_fga_per75",
        "style_usage_share",
    )
    creation = _feature_signal(
        values,
        "style_ast_per75",
        "style_ast_share",
    )
    spacing = _feature_signal(
        values,
        "style_fg3a_rate",
        "shot_corner3_rate",
        "shot_above_break3_rate",
    )
    defense = _feature_signal(
        values,
        "style_stl_per75",
    )
    interior = _feature_signal(
        values,
        "style_oreb_per75",
        "style_dreb_per75",
        "style_blk_per75",
        "height_inches",
        "weight_lbs",
        "wingspan_inches",
    )
    offense_context = _feature_signal(
        values,
        "style_usage_share",
        "style_ast_share",
    )
    return {
        "scoring": scoring,
        "creation": creation,
        "spacing": spacing,
        "defense": defense,
        "interior": interior,
        "offense_context": offense_context,
    }


def _fallback_role_label(scores: Dict[str, float]) -> str:
    scoring = scores["scoring"]
    creation = scores["creation"]
    spacing = scores["spacing"]
    defense = scores["defense"]
    interior = scores["interior"]
    offense_context = scores["offense_context"]

    if scoring >= 0.45 and creation < 0.55:
        return "Role Scorer"
    if creation >= 0.35 and offense_context >= 0.10:
        return "Secondary Creator"
    if spacing >= 0.25:
        return "Spacing Wing"
    if defense >= 0.25:
        return "Defensive Specialist"
    if interior >= 0.25:
        return "Utility Forward"
    if scoring >= 0.25:
        return "Role Scorer"

    fallback_options = [
        ("spacing", "Spacing Wing"),
        ("creation", "Secondary Creator"),
        ("defense", "Defensive Specialist"),
        ("interior", "Utility Forward"),
        ("scoring", "Role Scorer"),
    ]
    signal_name, label = max(fallback_options, key=lambda item: scores[item[0]])
    if scores[signal_name] >= 0.10:
        return label
    return "Connector Wing"


def _emerging_base_archetype_label(normalized_values: Dict[str, float]) -> str:
    scores = _role_signal_scores(normalized_values)
    emerging_options = [
        ("scoring", "Emerging Scorer"),
        ("spacing", "Emerging Shooter"),
        ("creation", "Emerging Creator"),
        ("defense", "Emerging Stopper"),
        ("interior", "Emerging Big"),
    ]
    signal_name, label = max(emerging_options, key=lambda item: scores[item[0]])
    best_score = scores[signal_name]
    if best_score >= 0.15:
        return label
    if best_score >= 0.0:
        return "Emerging Connector"
    return "Emerging Role"


def _label_cluster(
    center_values: Dict[str, float],
    *,
    allow_primary_creator: bool = True,
    allow_big: bool = True,
) -> str:
    """Map a baseline cluster center to a human-readable public archetype."""
    scores = _role_signal_scores(center_values)
    scoring = scores["scoring"]
    creation = scores["creation"]
    spacing = scores["spacing"]
    defense = scores["defense"]
    interior = scores["interior"]
    offense_context = scores["offense_context"]

    if allow_big and interior >= 0.7 and spacing >= 0.15:
        return "Stretch Big"
    if allow_big and interior >= 0.7:
        return "Interior Big"
    if allow_primary_creator and creation >= 0.75 and offense_context >= 0.35:
        return "Primary Creator"
    if scoring >= 0.7 and creation < 0.9:
        return "Scoring Guard"
    if defense >= 0.2 and spacing >= 0.1:
        return "Two-Way Wing"
    return _fallback_role_label(scores)


def _archetype_id_suffix(label: str) -> str:
    return (
        label.lower()
        .replace(" - ", "_")
        .replace("/", "_")
        .replace(" ", "_")
        .replace("-", "_")
    )


def _numeric_value(values: Dict[str, Any], name: str, default: float = 0.0) -> float:
    value = values.get(name)
    if value is None or (isinstance(value, str) and not value):
        return default
    try:
        if pd.isna(value):
            return default
    except TypeError:
        pass
    return float(value)


def _optional_numeric_value(values: Dict[str, Any], name: str) -> float | None:
    value = values.get(name)
    if value is None or (isinstance(value, str) and not value):
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _position_tokens(position: Any) -> set[str]:
    if position is None or pd.isna(position) or position == "":
        return set()
    tokens = re.split(r"[^a-z0-9]+", str(position).lower())
    resolved: set[str] = set()
    for token in tokens:
        if token in {"g", "pg", "sg", "guard", "guards"}:
            resolved.add("G")
        elif token in {"f", "sf", "pf", "forward", "forwards"}:
            resolved.add("F")
        elif token in {"c", "center", "centre", "centers", "centres"}:
            resolved.add("C")
    return resolved


def _is_guard_only_position(position_tokens: set[str]) -> bool:
    return "G" in position_tokens and not ({"F", "C"} & position_tokens)


def _meets_physical_profile(
    raw_values: Dict[str, Any],
    *,
    height_inches: float,
    weight_lbs: float,
    wingspan_inches: float,
    required_hits: int = 2,
) -> bool:
    checks = []
    height = _optional_numeric_value(raw_values, "height_inches")
    weight = _optional_numeric_value(raw_values, "weight_lbs")
    wingspan = _optional_numeric_value(raw_values, "wingspan_inches")
    if height is not None:
        checks.append(height >= height_inches)
    if weight is not None:
        checks.append(weight >= weight_lbs)
    if wingspan is not None:
        checks.append(wingspan >= wingspan_inches)
    if not checks:
        return False
    return sum(checks) >= min(required_hits, len(checks))


def _has_big_physical_profile(raw_values: Dict[str, Any]) -> bool:
    height = _optional_numeric_value(raw_values, "height_inches")
    wingspan = _optional_numeric_value(raw_values, "wingspan_inches")
    return (
        _meets_physical_profile(
            raw_values,
            height_inches=80.0,
            weight_lbs=230.0,
            wingspan_inches=84.0,
        )
        or (height is not None and height >= 82.0)
        or (wingspan is not None and wingspan >= 86.0)
    )


def _has_forward_physical_profile(raw_values: Dict[str, Any]) -> bool:
    height = _optional_numeric_value(raw_values, "height_inches")
    return _meets_physical_profile(
        raw_values,
        height_inches=78.0,
        weight_lbs=215.0,
        wingspan_inches=81.0,
    ) or (height is not None and height >= 80.0)


def _has_large_guard_physical_profile(raw_values: Dict[str, Any]) -> bool:
    return _meets_physical_profile(
        raw_values,
        height_inches=77.0,
        weight_lbs=210.0,
        wingspan_inches=80.0,
        required_hits=1,
    )


def _position_buckets(raw_values: Dict[str, Any]) -> set[str]:
    position_tokens = _position_tokens(raw_values.get("position"))
    buckets: set[str] = set()
    if _is_guard_only_position(position_tokens):
        buckets.add("guard")
        if _has_large_guard_physical_profile(raw_values):
            buckets.add("large_guard")
        return buckets

    if "C" in position_tokens:
        buckets.add("big")
        return buckets

    if "G" in position_tokens:
        buckets.update({"guard", "wing"})
    if "F" in position_tokens:
        buckets.update({"wing", "forward"})

    if _has_big_physical_profile(raw_values):
        buckets.add("big")
    elif _has_forward_physical_profile(raw_values):
        buckets.update({"forward", "wing"})

    return buckets or {"unknown"}


def _base_archetype_eligible(base_label: str, raw_values: Dict[str, Any]) -> bool:
    buckets = _position_buckets(raw_values)
    if "unknown" in buckets:
        return True
    if base_label in GUARD_ARCHETYPE_LABELS:
        return "guard" in buckets and "big" not in buckets
    if base_label in LARGE_GUARD_ARCHETYPE_LABELS:
        return "large_guard" in buckets and "big" not in buckets
    if base_label in WING_ARCHETYPE_LABELS:
        return bool({"guard", "wing"} & buckets) and "big" not in buckets
    if base_label in FORWARD_ARCHETYPE_LABELS:
        return "forward" in buckets and "big" not in buckets
    if base_label in BIG_ARCHETYPE_LABELS:
        return "big" in buckets
    return True


def _role_candidate_scores(normalized_values: Dict[str, float]) -> Dict[str, float]:
    scores = _role_signal_scores(normalized_values)
    scoring = scores["scoring"]
    creation = scores["creation"]
    spacing = scores["spacing"]
    defense = scores["defense"]
    interior = scores["interior"]
    offense_context = scores["offense_context"]
    return {
        "Scoring Guard": scoring if creation < 0.9 else scoring * 0.4,
        "Spacing Guard": spacing,
        "Big Guard": max(scoring, creation, spacing),
        "Role Scorer": max(scoring, scoring * 0.9 if creation < 0.55 else 0.0),
        "Secondary Creator": max(creation, creation + offense_context * 0.25),
        "Two-Way Wing": defense + spacing * 0.5,
        "Spacing Wing": spacing,
        "Connector Wing": max(creation, spacing, defense, 0.05),
        "Defensive Specialist": defense,
        "Utility Forward": max(interior, defense),
        "Stretch Forward": spacing + interior * 0.5,
        "Interior Forward": interior,
        "Stretch Big": interior + spacing * 0.75,
        "Interior Big": interior,
    }


def _position_eligible_fallback_label(
    normalized_values: Dict[str, float],
    raw_values: Dict[str, Any],
) -> str:
    candidates = _role_candidate_scores(normalized_values)
    ranked = sorted(candidates.items(), key=lambda item: item[1], reverse=True)
    for label, score in ranked:
        if score >= 0.10 and _base_archetype_eligible(label, raw_values):
            return label

    for label in (
        "Role Scorer",
        "Secondary Creator",
        "Defensive Specialist",
        "Utility Forward",
        "Connector Wing",
        "Interior Big",
    ):
        if _base_archetype_eligible(label, raw_values):
            return label
    return "Role Scorer"


def _position_guard_label(
    candidate_label: str,
    normalized_values: Dict[str, float],
    raw_values: Dict[str, Any],
) -> str:
    if not _base_archetype_eligible(candidate_label, raw_values):
        return _position_eligible_fallback_label(normalized_values, raw_values)
    return candidate_label


def _player_base_archetype_label(
    *,
    cluster_base_label: str,
    normalized_values: Dict[str, float],
    raw_values: Dict[str, Any],
) -> str:
    if cluster_base_label == "Primary Creator":
        team_offense_rank = _numeric_value(
            raw_values,
            "team_offense_contribution_rank",
            default=999.0,
        )
        if team_offense_rank <= 1:
            return "Primary Creator"
        return _position_guard_label(
            _label_cluster(normalized_values, allow_primary_creator=False),
            normalized_values,
            raw_values,
        )

    if cluster_base_label in {"Stretch Big", "Interior Big"}:
        return _position_guard_label(cluster_base_label, normalized_values, raw_values)

    if cluster_base_label in BROAD_ARCHETYPE_LABELS:
        return _position_guard_label(
            _label_cluster(normalized_values, allow_primary_creator=False),
            normalized_values,
            raw_values,
        )

    return _position_guard_label(cluster_base_label, normalized_values, raw_values)


def _player_archetype_display(
    *,
    base_label: str,
    normalized_values: Dict[str, float],
    cluster_index: int,
) -> Tuple[str, str, str]:
    top_traits = _rank_similarity_traits(normalized_values, limit=3, positive_only=True)
    if top_traits:
        label = f"{base_label} - {' / '.join(trait.title() for trait in top_traits)}"
    else:
        label = f"{base_label} - Profile {cluster_index + 1}"
    return label, _build_cluster_summary(label, top_traits), ", ".join(top_traits)


def _build_cluster_summary(archetype_label: str, top_traits: List[str]) -> str:
    if not top_traits:
        return archetype_label
    return f"{archetype_label} driven by {', '.join(top_traits)}."


def _validate_similarity_output_frames(
    features_df: pd.DataFrame, archetypes_df: pd.DataFrame
) -> None:
    if features_df.empty or archetypes_df.empty:
        raise ValueError("Similarity outputs must not be empty")

    feature_dupes = features_df.duplicated(subset=["season", "player_id"]).any()
    archetype_dupes = archetypes_df.duplicated(subset=["season", "player_id"]).any()
    if feature_dupes:
        raise ValueError(
            "Duplicate season/player rows found in player_similarity_features"
        )
    if archetype_dupes:
        raise ValueError("Duplicate season/player rows found in player_archetypes")

    if features_df["player_id"].isna().any() or archetypes_df["player_id"].isna().any():
        raise ValueError("player_id must not be null in similarity outputs")

    base_labels = {
        str(value).split(" - ", maxsplit=1)[0]
        for value in archetypes_df["archetype_label"].dropna()
    }
    invalid_labels = base_labels - BASE_ARCHETYPE_LABELS
    if invalid_labels:
        raise ValueError(
            f"Unexpected archetype labels detected: {sorted(invalid_labels)}"
        )

    invalid_position_assignments: List[str] = []
    physical_profiles = {
        (row["season"], row["player_id"]): {
            name: row.get(name)
            for name in ("height_inches", "weight_lbs", "wingspan_inches")
        }
        for _, row in features_df.iterrows()
    }
    for source_name, frame in (
        ("player_similarity_features", features_df),
        ("player_archetypes", archetypes_df),
    ):
        for _, row in frame.iterrows():
            label = str(row.get("archetype_label") or "")
            base_label = label.split(" - ", maxsplit=1)[0]
            raw_values = row.to_dict()
            if source_name == "player_archetypes":
                # The compact archetype table omits measurements. Validate its
                # label against the same player's feature evidence, not absent fields.
                for name, value in physical_profiles.get(
                    (row["season"], row["player_id"]), {}
                ).items():
                    if name not in raw_values:
                        raw_values[name] = value
            if _base_archetype_eligible(base_label, raw_values):
                continue
            invalid_position_assignments.append(
                f"{source_name}:{row.get('player_id')}:{row.get('player_name')}:{label}"
            )
    if invalid_position_assignments:
        raise ValueError(
            "Archetype labels require eligible position and physical profile: "
            f"{invalid_position_assignments[:10]}"
        )


def _effective_cluster_count(
    *, requested_clusters: int, row_count: int, minimum_clusters: int
) -> int:
    if row_count <= 0:
        return 0
    requested = max(1, int(requested_clusters))
    if row_count < minimum_clusters:
        return min(requested, row_count)
    return min(max(requested, minimum_clusters), row_count)


def _candidate_cluster_counts(
    *, requested_clusters: int, row_count: int, minimum_clusters: int
) -> List[int]:
    effective = _effective_cluster_count(
        requested_clusters=requested_clusters,
        row_count=row_count,
        minimum_clusters=minimum_clusters,
    )
    return [effective] if effective else []


def _feature_display_label(feature_name: str) -> str:
    """Human-readable name for a similarity feature (for axis annotations)."""
    label = SIMILARITY_TRAIT_LABELS.get(feature_name)
    if label:
        return label
    return feature_name.replace("_", " ")


def _axis_drivers(loadings: Any, *, limit: int = 3) -> List[str]:
    """Top features (by absolute PCA loading) that define an axis."""
    import numpy as np

    order = np.argsort(np.abs(loadings))[::-1]
    drivers: List[str] = []
    for index in order:
        label = _feature_display_label(SIMILARITY_FEATURE_COLUMNS[int(index)])
        if label not in drivers:
            drivers.append(label)
        if len(drivers) >= limit:
            break
    return drivers


def _axis_pole(loadings: Any, *, positive: bool, limit: int = 2) -> List[str]:
    """Features that pull players toward one end of an axis."""
    import numpy as np

    signed = np.asarray(loadings, dtype=float) * (1.0 if positive else -1.0)
    order = np.argsort(signed)[::-1]
    pole: List[str] = []
    for index in order:
        if signed[int(index)] <= 1e-6:
            break
        label = _feature_display_label(SIMILARITY_FEATURE_COLUMNS[int(index)])
        if label not in pole:
            pole.append(label)
        if len(pole) >= limit:
            break
    return pole


@dataclass(frozen=True)
class SimilarityProjection:
    coords: Any
    axes: List[Dict[str, Any]]
    compass: List[Dict[str, Any]]
    mean: Any
    components: Any


def _project_similarity_vectors(
    model_values: Any,
    *,
    random_state: int = RANDOM_STATE,
) -> SimilarityProjection:
    """Project the L2-normalized similarity vectors to 3D with PCA.

    The projection runs on the same vectors the served similarity uses, so
    spatial proximity on the map tracks the similarity metric. Each component's
    sign is fixed so its largest loading is positive; refits on new weekly data
    therefore keep a stable orientation instead of flipping axes. Every axis is
    labeled by the features at each end (its poles), and a compass records the
    3D direction in which each feature family increases (a "feature clock").
    When there are fewer samples or features than requested components, the
    extra coordinate columns are padded with zeros so the output shape is
    stable. Coordinates are an approximate map only.
    """
    import numpy as np
    from sklearn.decomposition import PCA

    n_samples, n_features = model_values.shape
    coords = np.zeros((n_samples, PROJECTION_COMPONENTS), dtype=float)
    components_matrix = np.zeros((PROJECTION_COMPONENTS, n_features), dtype=float)
    mean = np.zeros(n_features, dtype=float)
    axes: List[Dict[str, Any]] = [
        {
            "key": key,
            "variance": 0.0,
            "drivers": [],
            "positive_pole": [],
            "negative_pole": [],
        }
        for key in PROJECTION_COLUMNS
    ]
    components = min(PROJECTION_COMPONENTS, n_samples, n_features)
    if components < 1:
        return SimilarityProjection(coords, axes, [], mean, components_matrix)

    pca = PCA(n_components=components, svd_solver="full", random_state=random_state)
    pca.fit(model_values)
    fitted = np.array(pca.components_, dtype=float)
    for index in range(components):
        anchor = int(np.argmax(np.abs(fitted[index])))
        if fitted[index, anchor] < 0:
            fitted[index] = -fitted[index]
    mean = np.array(pca.mean_, dtype=float)
    components_matrix[:components] = fitted
    coords[:, :components] = (model_values - mean) @ fitted.T
    for index in range(components):
        axes[index]["variance"] = round(float(pca.explained_variance_ratio_[index]), 4)
        axes[index]["drivers"] = _axis_drivers(fitted[index])
        axes[index]["positive_pole"] = _axis_pole(fitted[index], positive=True)
        axes[index]["negative_pole"] = _axis_pole(fitted[index], positive=False)

    compass = _feature_family_compass(components_matrix)
    return SimilarityProjection(
        np.round(coords, 5), axes, compass, mean, components_matrix
    )


def _transform_with_projection(projection: SimilarityProjection, values: Any) -> Any:
    import numpy as np

    return np.round((values - projection.mean) @ projection.components.T, 5)


def _feature_family_compass(components_matrix: Any) -> List[Dict[str, Any]]:
    """Direction in 3D in which each feature family increases."""
    import numpy as np

    vectors: Dict[str, Any] = {}
    for index, feature_name in enumerate(SIMILARITY_FEATURE_COLUMNS):
        family = SIMILARITY_FEATURE_FAMILIES[feature_name]
        weight = SIMILARITY_FEATURE_WEIGHTS[feature_name]
        contribution = components_matrix[:, index] * weight
        vectors[family] = (
            vectors.get(family, np.zeros(PROJECTION_COMPONENTS)) + contribution
        )
    strengths = {
        family: float(np.linalg.norm(vector)) for family, vector in vectors.items()
    }
    max_strength = max(strengths.values(), default=0.0)
    compass: List[Dict[str, Any]] = []
    for family in SIMILARITY_FAMILY_WEIGHTS:
        vector = vectors.get(family)
        if vector is None or strengths[family] <= 1e-9 or max_strength <= 1e-9:
            continue
        direction = vector / strengths[family]
        compass.append(
            {
                "family": family,
                "label": SIMILARITY_FAMILY_LABELS[family],
                "direction": [round(float(value), 4) for value in direction],
                "strength": round(strengths[family] / max_strength, 4),
            }
        )
    return compass


def _projection_quality(model_values: Any, coords: Any) -> Dict[str, Any]:
    """How faithfully the 3D map keeps each player's true neighborhood.

    trustworthiness (sklearn) penalizes points that look close on the map but
    are far in the full space; neighbor_overlap is the average share of each
    player's true top-k matches that are also among its top-k map neighbors.
    """
    import numpy as np
    from sklearn.manifold import trustworthiness

    n_samples = int(len(model_values))
    k = min(PROJECTION_QUALITY_NEIGHBORS, max(n_samples // 2 - 1, 0))
    if k < 1:
        return {"neighbors": 0, "trustworthiness": None, "neighbor_overlap": None}
    trust = float(trustworthiness(model_values, coords, n_neighbors=k))
    full = _pairwise_squared_distances(model_values)
    mapped = _pairwise_squared_distances(coords)
    np.fill_diagonal(full, np.inf)
    np.fill_diagonal(mapped, np.inf)
    full_top = np.argsort(full, axis=1)[:, :k]
    mapped_top = np.argsort(mapped, axis=1)[:, :k]
    overlap = np.mean(
        [
            len(set(full_top[row].tolist()) & set(mapped_top[row].tolist())) / k
            for row in range(n_samples)
        ]
    )
    return {
        "neighbors": int(k),
        "trustworthiness": round(trust, 4),
        "neighbor_overlap": round(float(overlap), 4),
    }


def _pairwise_squared_distances(values: Any) -> Any:
    import numpy as np

    squared = np.sum(values**2, axis=1)
    distances = squared[:, None] + squared[None, :] - 2.0 * values @ values.T
    return np.maximum(distances, 0.0)


def _centroid_confidence(model_values: Any, labels: Any) -> List[float]:
    import numpy as np

    labels = np.asarray(labels)
    confidence = np.zeros(len(labels), dtype=float)
    for label in sorted(set(labels.tolist())):
        mask = labels == label
        if label < 0 or not mask.any():
            continue
        cluster_values = model_values[mask]
        center = cluster_values.mean(axis=0)
        distances = np.linalg.norm(cluster_values - center, axis=1)
        max_distance = float(distances.max()) if len(distances) else 0.0
        if max_distance <= 1e-9:
            confidence[mask] = 1.0
        else:
            confidence[mask] = 1.0 - distances / max_distance
    return [round(float(max(0.0, min(value, 1.0))), 4) for value in confidence]


def _evaluate_cluster_labels(model_values: Any, labels: Any) -> Dict[str, Any]:
    import numpy as np
    from sklearn.metrics import silhouette_score

    labels = np.asarray(labels)
    row_count = int(len(labels))
    assigned_mask = labels >= 0
    assigned_count = int(assigned_mask.sum())
    coverage = assigned_count / row_count if row_count else 0.0
    assigned_labels = labels[assigned_mask]
    cluster_counts = {
        str(int(label)): int(count)
        for label, count in zip(
            *np.unique(assigned_labels, return_counts=True), strict=False
        )
    }
    noise_count = int(row_count - assigned_count)
    cluster_count = len(cluster_counts)
    max_share = (
        max(cluster_counts.values()) / assigned_count
        if assigned_count and cluster_counts
        else 1.0
    )
    balance_score = max(0.0, 1.0 - max_share)

    silhouette = 0.0
    silhouette_normalized = 0.0
    if cluster_count >= 2 and assigned_count > cluster_count:
        try:
            silhouette = float(
                silhouette_score(model_values[assigned_mask], assigned_labels)
            )
            silhouette_normalized = max(0.0, min((silhouette + 1.0) / 2.0, 1.0))
        except ValueError:
            silhouette = 0.0
    score = 0.55 * silhouette_normalized + 0.25 * balance_score + 0.20 * coverage
    return {
        "score": round(float(score), 4),
        "silhouette": round(float(silhouette), 4),
        "silhouette_normalized": round(float(silhouette_normalized), 4),
        "balance_score": round(float(balance_score), 4),
        "coverage_score": round(float(coverage), 4),
        "assigned_player_count": assigned_count,
        "unclassified_player_count": noise_count,
        "cluster_count": cluster_count,
        "cluster_counts": cluster_counts,
    }


def _fit_similarity_model_candidates(
    model_values: Any,
    *,
    effective_clusters: int,
) -> Dict[str, Dict[str, Any]]:
    import numpy as np
    from sklearn.cluster import HDBSCAN, AgglomerativeClustering, KMeans
    from sklearn.mixture import GaussianMixture

    candidates: Dict[str, Dict[str, Any]] = {}

    kmeans = KMeans(
        n_clusters=effective_clusters,
        n_init=KMEANS_N_INIT,
        random_state=RANDOM_STATE,
    )
    kmeans_labels = kmeans.fit_predict(model_values)
    distances = np.linalg.norm(
        model_values - kmeans.cluster_centers_[kmeans_labels], axis=1
    )
    confidence_by_row: List[float] = []
    for row_index, cluster_index in enumerate(kmeans_labels):
        cluster_distances = distances[kmeans_labels == cluster_index]
        max_distance = float(cluster_distances.max()) if len(cluster_distances) else 0.0
        if max_distance <= 1e-9:
            confidence = 1.0
        else:
            confidence = 1.0 - float(distances[row_index]) / max_distance
        confidence_by_row.append(round(max(0.0, min(confidence, 1.0)), 4))
    candidates["kmeans"] = {
        "labels": kmeans_labels,
        "confidence": confidence_by_row,
        "metadata": {"n_init": KMEANS_N_INIT},
    }

    gmm = GaussianMixture(
        n_components=effective_clusters,
        covariance_type="full",
        n_init=KMEANS_N_INIT,
        random_state=RANDOM_STATE,
    )
    gmm_labels = gmm.fit_predict(model_values)
    gmm_probs = gmm.predict_proba(model_values).max(axis=1)
    candidates["gmm"] = {
        "labels": gmm_labels,
        "confidence": [round(float(value), 4) for value in gmm_probs],
        "metadata": {"n_components": effective_clusters},
    }

    agglomerative = AgglomerativeClustering(n_clusters=effective_clusters)
    agglomerative_labels = agglomerative.fit_predict(model_values)
    candidates["agglomerative"] = {
        "labels": agglomerative_labels,
        "confidence": _centroid_confidence(model_values, agglomerative_labels),
        "metadata": {"n_clusters": effective_clusters},
    }

    min_cluster_size = max(2, min(8, len(model_values) // 6 or 2))
    hdbscan = HDBSCAN(min_cluster_size=min_cluster_size, min_samples=1)
    hdbscan_labels = hdbscan.fit_predict(model_values)
    probabilities = getattr(hdbscan, "probabilities_", None)
    if probabilities is None:
        hdbscan_confidence = [
            0.0 if int(label) < 0 else 1.0 for label in hdbscan_labels
        ]
    else:
        hdbscan_confidence = [round(float(value), 4) for value in probabilities]
    candidates["hdbscan"] = {
        "labels": hdbscan_labels,
        "confidence": hdbscan_confidence,
        "metadata": {"min_cluster_size": min_cluster_size, "min_samples": 1},
    }

    for key, payload in candidates.items():
        payload["evaluation"] = _evaluate_cluster_labels(
            model_values, payload["labels"]
        )
        payload["evaluation"]["model_key"] = key
        payload["evaluation"]["model_label"] = SIMILARITY_MODEL_LABELS[key]
        payload["evaluation"]["description"] = SIMILARITY_MODEL_DESCRIPTIONS[key]

    return candidates


def _select_recommended_model_key(candidates: Dict[str, Dict[str, Any]]) -> str:
    order = list(SIMILARITY_MODEL_LABELS)
    return max(
        candidates,
        key=lambda key: (
            candidates[key]["evaluation"]["score"],
            -order.index(key),
        ),
    )


def _build_model_assignment_results(
    modeling: pd.DataFrame,
    *,
    labels: Any,
    confidences: List[float],
    model_key: str,
) -> List[Dict[str, Any]]:
    import numpy as np

    labels = np.asarray(labels)
    cluster_summaries: Dict[int, Dict[str, Any]] = {}
    for cluster_index in sorted(set(labels.tolist())):
        cluster_rows = modeling[labels == cluster_index]
        center = {
            feature_name: float(cluster_rows[f"norm_{feature_name}"].mean())
            for feature_name in SIMILARITY_FEATURE_COLUMNS
        }
        top_traits = _rank_similarity_traits(center, limit=3, positive_only=True)
        base_label = "Emerging Role" if cluster_index < 0 else _label_cluster(center)
        cluster_summaries[int(cluster_index)] = {
            "archetype_id": f"{model_key}_{'unclassified' if cluster_index < 0 else int(cluster_index)}",
            "base_archetype_label": base_label,
            "top_traits": ", ".join(top_traits),
            "center": center,
            "cluster_size": int(len(cluster_rows)),
        }

    results: List[Dict[str, Any]] = []
    for row_index, (_, row) in enumerate(modeling.iterrows()):
        cluster_index = int(labels[row_index])
        normalized_values = {
            feature_name: float(row[f"norm_{feature_name}"])
            for feature_name in SIMILARITY_FEATURE_COLUMNS
        }
        raw_values = {
            feature_name: row.get(feature_name)
            for feature_name in SIMILARITY_FEATURE_COLUMNS
        }
        raw_values["position"] = row.get("position")
        raw_values.update({column: row.get(column) for column in TEAM_CONTEXT_COLUMNS})
        cluster_summary = cluster_summaries[cluster_index]
        if cluster_index < 0:
            base_label = _emerging_base_archetype_label(normalized_values)
        else:
            base_label = _player_base_archetype_label(
                cluster_base_label=str(cluster_summary["base_archetype_label"]),
                normalized_values=normalized_values,
                raw_values=raw_values,
            )
        label, summary, top_traits = _player_archetype_display(
            base_label=base_label,
            normalized_values=normalized_values,
            cluster_index=cluster_index,
        )
        if cluster_index < 0:
            summary = (
                f"{label} is an outlier profile for this model; it did not find "
                "a dense enough peer group."
            )
            archetype_id = f"{model_key}_{_archetype_id_suffix(base_label)}"
        else:
            archetype_id = cluster_summary["archetype_id"]
        results.append(
            {
                "model_key": model_key,
                "model_label": SIMILARITY_MODEL_LABELS[model_key],
                "description": SIMILARITY_MODEL_DESCRIPTIONS[model_key],
                "archetype_id": archetype_id,
                "archetype_label": label,
                "base_archetype_label": label.split(" - ", maxsplit=1)[0],
                "cluster_confidence": round(float(confidences[row_index]), 4),
                "top_traits": top_traits,
                "contrasting_traits": ", ".join(
                    _rank_similarity_traits(
                        normalized_values, limit=2, negative_only=True
                    )
                ),
                "archetype_summary": summary,
                "cluster_size": cluster_summary["cluster_size"],
            }
        )
    return results


def _shrink_toward_median(frame: pd.DataFrame, *, prefix: str = "") -> pd.DataFrame:
    """Pull small-sample rates toward the league median (empirical-Bayes style).

    ``prefix`` selects the previous-snapshot twins (``prev_``); the median comes
    from the current snapshot so both weeks shrink toward the same anchor.
    """
    shrunk = frame.copy()
    for feature_name, (exposure_column, prior_weight) in SHRINKAGE_EXPOSURE.items():
        column = f"{prefix}{feature_name}"
        exposure_name = (
            f"{prefix}{exposure_column}"
            if prefix and exposure_column.startswith("style_")
            else exposure_column
        )
        if column not in shrunk or exposure_name not in shrunk:
            continue
        values = pd.to_numeric(shrunk[column], errors="coerce")
        exposure = pd.to_numeric(shrunk[exposure_name], errors="coerce").fillna(0.0)
        reference = pd.to_numeric(frame.get(feature_name), errors="coerce")
        median = (
            float(reference.median())
            if reference is not None and reference.notna().any()
            else 0.0
        )
        exposure = exposure.clip(lower=0.0)
        shrunk[column] = (exposure * values + prior_weight * median) / (
            exposure + prior_weight
        )
    return shrunk


def _weight_vector() -> Any:
    import numpy as np

    return np.array(
        [SIMILARITY_FEATURE_WEIGHTS[name] for name in SIMILARITY_FEATURE_COLUMNS],
        dtype=float,
    )


def _previous_feature_frame(modeling: pd.DataFrame) -> pd.DataFrame | None:
    """Rebuild last refresh's feature matrix from prev_* columns, if present."""
    previous_columns = [
        f"{PREVIOUS_SNAPSHOT_PREFIX}{name}" for name in PREVIOUS_SNAPSHOT_FEATURES
    ]
    if not all(column in modeling for column in previous_columns):
        return None
    if modeling[previous_columns].isna().all().all():
        return None
    previous = modeling[SIMILARITY_FEATURE_COLUMNS].copy()
    for name in PREVIOUS_SNAPSHOT_FEATURES:
        previous[name] = modeling[f"{PREVIOUS_SNAPSHOT_PREFIX}{name}"]
    return previous


def _iso_date(value: Any) -> str | None:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date().isoformat()


def _model_run_metadata(
    working: pd.DataFrame,
    *,
    trained_at_utc: str,
    player_count: int,
    has_previous_snapshot: bool,
) -> Dict[str, Any]:
    first = working.iloc[0] if len(working) else pd.Series(dtype=object)
    weeks_raw = first.get("similarity_refresh_weeks") if len(working) else None
    try:
        refresh_weeks = (
            int(weeks_raw) if weeks_raw is not None and not pd.isna(weeks_raw) else None
        )
    except (TypeError, ValueError):
        refresh_weeks = None
    cutoff = _iso_date(first.get("similarity_cutoff_date")) if len(working) else None
    next_update = None
    if cutoff and refresh_weeks:
        next_update = (
            (pd.Timestamp(cutoff) + pd.Timedelta(days=7 * refresh_weeks))
            .date()
            .isoformat()
        )
    data_through = (
        _iso_date(first.get("similarity_data_through_date")) if len(working) else None
    )
    if data_through is None and "as_of_date" in working and len(working):
        data_through = _iso_date(working["as_of_date"].dropna().max())
    return {
        "model_version": MODEL_VERSION,
        "feature_set_version": FEATURE_SET_VERSION,
        "trained_at_utc": trained_at_utc,
        "cadence": "weekly"
        if refresh_weeks == 1
        else ("biweekly" if refresh_weeks == 2 else "per_pipeline_run"),
        "refresh_weeks": refresh_weeks,
        "cutoff_date": cutoff,
        "data_through_date": data_through,
        "previous_cutoff_date": _iso_date(first.get("similarity_previous_cutoff_date"))
        if len(working)
        else None,
        "next_update_date": next_update,
        "player_count": int(player_count),
        "has_previous_snapshot": bool(has_previous_snapshot),
    }


def _top_neighbor_ids(
    values: Any, player_ids: List[int], *, limit: int
) -> List[List[int]]:
    import numpy as np

    if len(values) < 2:
        return [[] for _ in player_ids]
    distances = _pairwise_squared_distances(values)
    np.fill_diagonal(distances, np.inf)
    # The diagonal sorts last but is still selected when the cohort is no
    # larger than the limit; never list a player as their own neighbor.
    count = min(limit, len(values) - 1)
    ordered = np.argsort(distances, axis=1, kind="stable")[:, :count]
    return [[int(player_ids[index]) for index in row] for row in ordered]


def _archetype_blends(
    model_values: Any,
    labels: Any,
    assignments: List[Dict[str, Any]],
    cluster_base_labels: Dict[int, str],
) -> List[List[Dict[str, Any]]]:
    """Soft membership: each player as a mix of the model's archetypes.

    Shares are a softmax over squared distances to every cluster centroid.
    The temperature is the median gap between each player's nearest and
    second-nearest centroid, so a typical player reads as roughly 70/30
    between their own archetype and the closest alternative. Shares are
    merged by base archetype label; small remainders (<8%) are dropped.
    """
    import numpy as np

    labels = np.asarray(labels)
    cluster_ids = sorted(int(label) for label in set(labels.tolist()) if label >= 0)
    if not cluster_ids:
        return [[] for _ in assignments]
    centroids = np.vstack(
        [model_values[labels == cid].mean(axis=0) for cid in cluster_ids]
    )
    squared = (
        np.sum(model_values**2, axis=1)[:, None]
        + np.sum(centroids**2, axis=1)[None, :]
        - 2.0 * model_values @ centroids.T
    )
    squared = np.maximum(squared, 0.0)
    if squared.shape[1] > 1:
        ordered = np.sort(squared, axis=1)
        gaps = ordered[:, 1] - ordered[:, 0]
        temperature = float(np.median(gaps))
    else:
        temperature = 1.0
    if temperature <= 1e-9:
        temperature = 1.0
    logits = -squared / temperature
    logits -= logits.max(axis=1, keepdims=True)
    weights = np.exp(logits)
    shares = weights / weights.sum(axis=1, keepdims=True)

    blends: List[List[Dict[str, Any]]] = []
    for row_index, assignment in enumerate(assignments):
        merged: Dict[str, float] = {}
        own_label = int(labels[row_index])
        for column, cluster_id in enumerate(cluster_ids):
            label = (
                assignment["base_archetype_label"]
                if cluster_id == own_label
                else cluster_base_labels.get(cluster_id, "Unclassified")
            )
            merged[label] = merged.get(label, 0.0) + float(shares[row_index, column])
        ranked = sorted(merged.items(), key=lambda item: (-item[1], item[0]))
        blends.append(
            [
                {"label": label, "share": round(share, 3)}
                for label, share in ranked[:3]
                if share >= 0.08
            ]
        )
    return blends


def _group_explanations(
    modeling: pd.DataFrame,
    assignments: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Describe each archetype group by the stats that set it apart.

    For every base archetype the map colors, report the features whose group
    mean z-score is furthest from the league, with the group's interquartile
    range in real units (a DimBridge-style "this region means ..." summary).
    """
    groups: Dict[str, List[int]] = {}
    for row_index, assignment in enumerate(assignments):
        groups.setdefault(assignment["base_archetype_label"], []).append(row_index)
    explanations: List[Dict[str, Any]] = []
    for label, rows in sorted(
        groups.items(), key=lambda item: (-len(item[1]), item[0])
    ):
        subset = modeling.iloc[rows]
        scored = []
        for feature_name in SIMILARITY_FEATURE_COLUMNS:
            z_mean = float(subset[f"norm_{feature_name}"].mean())
            scored.append((feature_name, z_mean))
        scored.sort(key=lambda item: abs(item[1]), reverse=True)
        defining = []
        for feature_name, z_mean in scored[:4]:
            raw = pd.to_numeric(subset[feature_name], errors="coerce").dropna()
            if raw.empty:
                continue
            defining.append(
                {
                    "feature": feature_name,
                    "label": _feature_display_label(feature_name),
                    "family": SIMILARITY_FEATURE_FAMILIES[feature_name],
                    "direction": "high" if z_mean >= 0 else "low",
                    "z": round(z_mean, 3),
                    "low": round(float(raw.quantile(0.25)), 4),
                    "high": round(float(raw.quantile(0.75)), 4),
                    "unit": SIMILARITY_FEATURE_UNITS.get(feature_name, ""),
                }
            )
        explanations.append(
            {"label": label, "player_count": len(rows), "defining": defining}
        )
    return explanations


def train_player_similarity_model(
    feature_df: pd.DataFrame,
    *,
    cluster_count: int = 10,
    minimum_cluster_count: int = MINIMUM_ARCHETYPE_CLUSTERS,
    trained_at_utc: str | None = None,
) -> SimilarityTrainingResult:
    """Train the public reference archetype baseline."""
    import numpy as np
    from sklearn.impute import SimpleImputer
    from sklearn.preprocessing import StandardScaler, normalize

    if trained_at_utc is None:
        trained_at_utc = pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds")

    _require_style_inputs(feature_df)
    working = _coerce_similarity_feature_frame(feature_df)
    if working.empty:
        raise ValueError("Cannot build similarity outputs from an empty feature frame")

    modeling = working[working["sample_status"] != "insufficient_sample"].copy()
    if modeling.empty:
        raise ValueError("No players meet the minimum sample threshold for similarity")

    modeling = modeling.sort_values(["season", "player_id"]).reset_index(drop=True)
    shrunk_modeling = _shrink_toward_median(modeling)
    shrunk_previous = _shrink_toward_median(modeling, prefix=PREVIOUS_SNAPSHOT_PREFIX)
    for name in PREVIOUS_SNAPSHOT_FEATURES:
        column = f"{PREVIOUS_SNAPSHOT_PREFIX}{name}"
        if column in shrunk_previous:
            shrunk_modeling[column] = shrunk_previous[column]
    feature_matrix, empty_columns = _prepare_feature_matrix(shrunk_modeling)
    for column in empty_columns:
        modeling[column] = 0.0

    imputer = SimpleImputer(strategy="median")
    imputed_values = imputer.fit_transform(feature_matrix)
    scaler = StandardScaler()
    scaled_values = scaler.fit_transform(imputed_values)
    weights = _weight_vector()
    model_values = normalize(scaled_values * weights, norm="l2")

    effective_clusters = _effective_cluster_count(
        requested_clusters=cluster_count,
        row_count=len(model_values),
        minimum_clusters=minimum_cluster_count,
    )
    if effective_clusters <= 0:
        raise ValueError("Cannot choose clusters for an empty feature matrix")

    normalized_columns = {
        f"norm_{feature_name}": scaled_values[:, index]
        for index, feature_name in enumerate(SIMILARITY_FEATURE_COLUMNS)
    }
    modeling = modeling.assign(**normalized_columns)

    projection = _project_similarity_vectors(model_values)
    for index, column in enumerate(PROJECTION_COLUMNS):
        modeling[column] = projection.coords[:, index]
    # Axis annotations are model-run metadata; store the same JSON on every row
    # so the serving layer can read it from the projection table.
    modeling["projection_axes"] = json.dumps(projection.axes)
    projection_quality = _projection_quality(model_values, projection.coords)

    player_ids = [int(value) for value in modeling["player_id"].tolist()]
    current_neighbors = _top_neighbor_ids(
        model_values, player_ids, limit=NEIGHBOR_HISTORY_LIMIT
    )
    previous_coords = None
    role_shift: List[float | None] = [None] * len(modeling)
    previous_neighbors: List[List[int]] = [[] for _ in player_ids]
    previous_frame = _previous_feature_frame(shrunk_modeling)
    has_previous = previous_frame is not None
    if previous_frame is not None:
        if "prev_style_games" in modeling:
            previous_games = pd.to_numeric(
                modeling["prev_style_games"], errors="coerce"
            ).fillna(0)
        else:
            previous_games = pd.Series(0, index=modeling.index)
        has_history = (previous_games >= 5).to_numpy()
        previous_values = normalize(
            scaler.transform(
                imputer.transform(previous_frame[SIMILARITY_FEATURE_COLUMNS])
            )
            * weights,
            norm="l2",
        )
        previous_coords = _transform_with_projection(projection, previous_values)
        shift = np.linalg.norm(model_values - previous_values, axis=1)
        role_shift = [
            round(float(value), 4) if has_history[index] else None
            for index, value in enumerate(shift)
        ]
        history_rows = np.flatnonzero(has_history)
        if len(history_rows) > 1:
            history_ids = [player_ids[index] for index in history_rows]
            history_neighbors = _top_neighbor_ids(
                previous_values[history_rows], history_ids, limit=NEIGHBOR_HISTORY_LIMIT
            )
            for offset, row_index in enumerate(history_rows):
                previous_neighbors[int(row_index)] = history_neighbors[offset]
        else:
            has_previous = False

    candidates = _fit_similarity_model_candidates(
        model_values,
        effective_clusters=effective_clusters,
    )
    recommended_model_key = _select_recommended_model_key(candidates)
    model_evaluations = [
        candidates[key]["evaluation"] for key in SIMILARITY_MODEL_LABELS
    ]

    per_model_assignments = {
        model_key: _build_model_assignment_results(
            modeling,
            labels=payload["labels"],
            confidences=payload["confidence"],
            model_key=model_key,
        )
        for model_key, payload in candidates.items()
    }
    per_model_blends: Dict[str, List[List[Dict[str, Any]]]] = {}
    group_explanations: Dict[str, List[Dict[str, Any]]] = {}
    for model_key, payload in candidates.items():
        assignments = per_model_assignments[model_key]
        cluster_label_counts: Dict[int, Counter[str]] = {}
        for row_index, label in enumerate(np.asarray(payload["labels"]).tolist()):
            if label >= 0:
                cluster_label_counts.setdefault(int(label), Counter())[
                    assignments[row_index]["base_archetype_label"]
                ] += 1
        cluster_base_labels = {
            cluster_id: min(counts.items(), key=lambda item: (-item[1], item[0]))[0]
            for cluster_id, counts in cluster_label_counts.items()
        }
        per_model_blends[model_key] = _archetype_blends(
            model_values, payload["labels"], assignments, cluster_base_labels
        )
        group_explanations[model_key] = _group_explanations(modeling, assignments)

    run_metadata = _model_run_metadata(
        working,
        trained_at_utc=trained_at_utc,
        player_count=len(modeling),
        has_previous_snapshot=has_previous,
    )
    model_evaluation_json = json.dumps(
        {
            "recommended_model_key": recommended_model_key,
            "baseline_model_key": BASELINE_MODEL_KEY,
            "models": model_evaluations,
            "model_run": run_metadata,
            "projection": {
                "method": PROJECTION_METHOD,
                "quality": projection_quality,
                "compass": projection.compass,
            },
            "feature_families": [
                {
                    "family": family,
                    "label": SIMILARITY_FAMILY_LABELS[family],
                    "weight": SIMILARITY_FAMILY_WEIGHTS[family],
                }
                for family in SIMILARITY_FAMILY_WEIGHTS
            ],
            "groups": group_explanations,
        }
    )

    active_assignments = per_model_assignments[recommended_model_key]
    modeling["active_model_key"] = recommended_model_key
    modeling["recommended_model_key"] = recommended_model_key
    modeling["model_evaluation_json"] = model_evaluation_json
    modeling["model_results_json"] = [
        json.dumps(
            {
                "recommended_model_key": recommended_model_key,
                "baseline_model_key": BASELINE_MODEL_KEY,
                "models": [
                    {
                        **per_model_assignments[model_key][row_index],
                        "archetype_blend": per_model_blends[model_key][row_index],
                        "is_recommended": model_key == recommended_model_key,
                        "is_baseline": model_key == BASELINE_MODEL_KEY,
                    }
                    for model_key in SIMILARITY_MODEL_LABELS
                ],
                "history": {
                    "previous_projection": (
                        [float(value) for value in previous_coords[row_index]]
                        if previous_coords is not None
                        and role_shift[row_index] is not None
                        else None
                    ),
                    "role_shift": role_shift[row_index],
                    "neighbor_ids": current_neighbors[row_index],
                    "previous_neighbor_ids": previous_neighbors[row_index],
                },
            }
        )
        for row_index in range(len(modeling))
    ]

    modeling["cluster_confidence"] = [
        item["cluster_confidence"] for item in active_assignments
    ]
    modeling["top_traits"] = [item["top_traits"] for item in active_assignments]
    modeling["contrasting_traits"] = [
        item["contrasting_traits"] for item in active_assignments
    ]
    modeling["archetype_id"] = [item["archetype_id"] for item in active_assignments]
    modeling["archetype_label"] = [
        item["archetype_label"] for item in active_assignments
    ]
    modeling["archetype_summary"] = [
        item["archetype_summary"] for item in active_assignments
    ]

    features_df = modeling[
        [
            *OUTPUT_ID_COLUMNS,
            *TEAM_CONTEXT_COLUMNS,
            "archetype_id",
            "archetype_label",
            "cluster_confidence",
            "top_traits",
            "contrasting_traits",
            "archetype_summary",
            "active_model_key",
            "recommended_model_key",
            "model_results_json",
            "model_evaluation_json",
            *SIMILARITY_FEATURE_COLUMNS,
            *[f"norm_{feature_name}" for feature_name in SIMILARITY_FEATURE_COLUMNS],
            *PROJECTION_COLUMNS,
            "projection_axes",
        ]
    ].copy()

    archetypes_df = modeling[
        [
            *OUTPUT_ID_COLUMNS,
            *TEAM_CONTEXT_COLUMNS,
            "archetype_id",
            "archetype_label",
            "cluster_confidence",
            "top_traits",
            "archetype_summary",
            "active_model_key",
            "recommended_model_key",
            "model_results_json",
            "model_evaluation_json",
        ]
    ].copy()

    diagnostics = {
        "model_version": MODEL_VERSION,
        "model_scope": "public_reference_multi_model",
        "input_rows": int(len(working)),
        "trained_rows": int(len(modeling)),
        "requested_clusters": int(cluster_count),
        "minimum_clusters": int(minimum_cluster_count),
        "effective_clusters": int(effective_clusters),
        "candidate_cluster_counts": _candidate_cluster_counts(
            requested_clusters=cluster_count,
            row_count=len(modeling),
            minimum_clusters=minimum_cluster_count,
        ),
        "random_state": RANDOM_STATE,
        "feature_columns": list(SIMILARITY_FEATURE_COLUMNS),
        "feature_set_version": FEATURE_SET_VERSION,
        "feature_weighting": "family_weighted",
        "family_weights": dict(SIMILARITY_FAMILY_WEIGHTS),
        "feature_scaler": FEATURE_SCALER,
        "vector_normalization": MODEL_VECTOR_NORMALIZATION,
        "baseline_model_key": BASELINE_MODEL_KEY,
        "candidate_models": list(SIMILARITY_MODEL_LABELS),
        "recommended_model_key": recommended_model_key,
        "model_evaluations": model_evaluations,
        "projection_method": PROJECTION_METHOD,
        "projection_components": int(min(PROJECTION_COMPONENTS, len(modeling))),
        "projection_explained_variance": [axis["variance"] for axis in projection.axes],
        "projection_axes": projection.axes,
        "projection_quality": projection_quality,
        "model_run": run_metadata,
        "empty_imputed_features": empty_columns,
        "cluster_counts": candidates[recommended_model_key]["evaluation"][
            "cluster_counts"
        ],
        "kmeans_n_init": int(KMEANS_N_INIT),
    }

    _validate_similarity_output_frames(features_df, archetypes_df)
    return SimilarityTrainingResult(
        features=features_df,
        archetypes=archetypes_df,
        diagnostics=diagnostics,
    )


def build_player_similarity_outputs(
    feature_df: pd.DataFrame,
    *,
    cluster_count: int = 10,
) -> Dict[str, pd.DataFrame]:
    """Cluster players into public baseline archetypes."""
    result = train_player_similarity_model(feature_df, cluster_count=cluster_count)
    return {"features": result.features, "archetypes": result.archetypes}
