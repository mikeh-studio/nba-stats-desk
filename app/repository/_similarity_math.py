"""Pure similarity scoring for the served profile vectors.

Rows carry ``norm_<feature>`` z-scores. A player's similarity vector is those
z-scores times the family weights, L2-normalized; scores are ``1 / (1 + d)``
for the Euclidean distance ``d`` between unit vectors (monotonic with cosine).
Lenses re-score on a subset of feature families. Rows published by the older
equal-weight model are detected and scored on their own columns.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import cos, pi, sin, sqrt
from typing import Any, Iterable

from app.repository._constants import (
    LEGACY_SIMILARITY_FEATURE_COLUMNS,
    SIMILARITY_FAMILY_LABELS,
    SIMILARITY_FEATURE_COLUMNS,
    SIMILARITY_FEATURE_FAMILIES,
    SIMILARITY_FEATURE_WEIGHTS,
    SIMILARITY_LENSES,
    SIMILARITY_TRAIT_LABELS,
)
from app.repository._helpers import _to_float, _to_int

# Orbit axes: which family differences push a comp right / up / forward.
ORBIT_AXES: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    ("x", ("creation",), "Less creation", "More creation"),
    (
        "y",
        ("scoring_load", "shot_diet"),
        "Lighter scoring load",
        "Heavier scoring load",
    ),
    ("z", ("interior", "size"), "Smaller / perimeter", "Bigger / interior"),
)


@dataclass(frozen=True)
class FeatureSet:
    columns: tuple[str, ...]
    weights: dict[str, float]
    families: dict[str, str]
    is_legacy: bool


STYLE_FEATURE_SET = FeatureSet(
    columns=tuple(SIMILARITY_FEATURE_COLUMNS),
    weights=dict(SIMILARITY_FEATURE_WEIGHTS),
    families=dict(SIMILARITY_FEATURE_FAMILIES),
    is_legacy=False,
)
LEGACY_FEATURE_SET = FeatureSet(
    columns=tuple(LEGACY_SIMILARITY_FEATURE_COLUMNS),
    weights={name: 1.0 for name in LEGACY_SIMILARITY_FEATURE_COLUMNS},
    families={name: "overall" for name in LEGACY_SIMILARITY_FEATURE_COLUMNS},
    is_legacy=True,
)


# Columns only the weekly style model publishes. Size and shot-location
# columns exist in both models, so they cannot identify the version.
_STYLE_ONLY_COLUMNS = tuple(
    name
    for name in SIMILARITY_FEATURE_COLUMNS
    if name not in set(LEGACY_SIMILARITY_FEATURE_COLUMNS)
)


def detect_feature_set(rows: Iterable[dict[str, Any]]) -> FeatureSet:
    """Use the weekly style features when the published rows carry them."""
    for row in rows:
        if any(
            _to_float(row.get(f"norm_{name}")) is not None
            for name in _STYLE_ONLY_COLUMNS
        ):
            return STYLE_FEATURE_SET
    return LEGACY_FEATURE_SET


def lens_families(lens: str | None) -> tuple[str, ...] | None:
    if not lens or lens == "overall":
        return None
    return SIMILARITY_LENSES.get(lens)


def unit_vector(
    row: dict[str, Any],
    feature_set: FeatureSet,
    *,
    families: tuple[str, ...] | None = None,
) -> dict[str, float]:
    components: dict[str, float] = {}
    squared = 0.0
    for name in feature_set.columns:
        if families is not None and feature_set.families.get(name) not in families:
            continue
        value = _to_float(row.get(f"norm_{name}")) or 0.0
        component = value * feature_set.weights.get(name, 1.0)
        components[name] = component
        squared += component * component
    if squared <= 1e-12:
        return {name: 0.0 for name in components}
    norm = sqrt(squared)
    return {name: component / norm for name, component in components.items()}


def similarity_score(left: dict[str, float], right: dict[str, float]) -> float:
    squared = sum((right.get(name, 0.0) - value) ** 2 for name, value in left.items())
    return round(1.0 / (1.0 + sqrt(squared)), 4)


def _weighted_rms_distance(
    anchor: dict[str, Any],
    candidate: dict[str, Any],
    feature_set: FeatureSet,
    families: tuple[str, ...],
    *,
    skip_missing: bool,
) -> float:
    weighted_sq = 0.0
    total_w_sq = 0.0
    for name in feature_set.columns:
        if feature_set.families.get(name) not in families:
            continue
        left = _to_float(anchor.get(f"norm_{name}"))
        right = _to_float(candidate.get(f"norm_{name}"))
        if left is None or right is None:
            if skip_missing:
                continue
            left = 0.0 if left is None else left
            right = 0.0 if right is None else right
        w_sq = feature_set.weights.get(name, 1.0) ** 2
        weighted_sq += w_sq * (right - left) ** 2
        total_w_sq += w_sq
    return sqrt(weighted_sq / total_w_sq) if total_w_sq > 0 else 0.0


def rank_neighbors(
    anchor: dict[str, Any],
    candidates: Iterable[dict[str, Any]],
    feature_set: FeatureSet,
    *,
    limit: int,
    lens: str | None = None,
    overall_vectors: dict[int, dict[str, float]] | None = None,
) -> list[tuple[dict[str, Any], float]]:
    families = lens_families(lens) if not feature_set.is_legacy else None
    anchor_vector = (
        unit_vector(anchor, feature_set, families=None) if families is None else None
    )
    anchor_id = _to_int(anchor.get("player_id"))
    scored: list[tuple[dict[str, Any], float, float]] = []
    for row in candidates:
        row_id = _to_int(row.get("player_id"))
        if anchor_id is not None and row_id == anchor_id:
            continue
        if row.get("sample_status") not in ("ready", "limited_sample"):
            continue
        if families is None:
            assert anchor_vector is not None  # built above when families is None
            vector = (
                overall_vectors[row_id]
                if overall_vectors is not None
                and row_id is not None
                and row_id in overall_vectors
                else unit_vector(row, feature_set, families=None)
            )
            distance = sqrt(
                sum(
                    (vector.get(name, 0.0) - value) ** 2
                    for name, value in anchor_vector.items()
                )
            )
        else:
            distance = _weighted_rms_distance(
                anchor, row, feature_set, families, skip_missing=False
            )
        scored.append((row, round(1.0 / (1.0 + distance), 4), distance))
    scored.sort(key=lambda item: (item[2], str(item[0].get("player_name") or "")))
    return [(row, score) for row, score, _ in scored[: max(limit, 0)]]


def family_breakdown(
    anchor: dict[str, Any],
    candidate: dict[str, Any],
    feature_set: FeatureSet,
) -> list[dict[str, Any]]:
    """Per-family match and direction of difference ("why they match").

    ``match`` is ``1 / (1 + distance)`` using family-weighted RMS z-score
    distance; ``difference`` is the candidate's mean z-score minus the
    anchor's (positive = more of it).
    """
    if feature_set.is_legacy:
        return []
    results: list[dict[str, Any]] = []
    for family, label in SIMILARITY_FAMILY_LABELS.items():
        names = [
            name for name in feature_set.columns if feature_set.families[name] == family
        ]
        if not names:
            continue
        distance = _weighted_rms_distance(
            anchor, candidate, feature_set, (family,), skip_missing=True
        )
        differences = []
        for name in names:
            left = _to_float(anchor.get(f"norm_{name}"))
            right = _to_float(candidate.get(f"norm_{name}"))
            if left is None or right is None:
                continue
            differences.append(right - left)
        difference = sum(differences) / len(differences) if differences else 0.0
        results.append(
            {
                "family": family,
                "label": label,
                "match": round(1.0 / (1.0 + distance), 4),
                "difference": round(difference, 3),
                "note": _difference_note(label, difference),
            }
        )
    return results


def _difference_note(label: str, difference: float) -> str:
    size = abs(difference)
    if size < 0.35:
        return f"Similar {label.lower()}"
    if label == "Size":
        word = "Bigger" if difference > 0 else "Smaller"
        return f"Much {word.lower()}" if size >= 1.0 else word
    word = "More" if difference > 0 else "Less"
    if size >= 1.0:
        return f"Much {word.lower()} {label.lower()}"
    return f"{word} {label.lower()}"


def orbit_position(
    breakdown: list[dict[str, Any]],
    score: float,
    *,
    best_score: float,
    worst_score: float,
    rank: int = 1,
    total: int = 1,
) -> dict[str, float]:
    """Place a comp around the anchor: radius = dissimilarity, direction = how it differs."""
    by_family = {item["family"]: item["difference"] for item in breakdown}
    direction = []
    for _, families, _, _ in ORBIT_AXES:
        values = [by_family.get(family, 0.0) for family in families]
        direction.append(sum(values) / len(values) if values else 0.0)
    length = sqrt(sum(value * value for value in direction))
    if length <= 1e-9:
        if total > 1:
            golden_angle = pi * (3.0 - sqrt(5.0))
            idx = max(rank - 1, 0)
            y = 1.0 - (2.0 * (idx + 0.5) / total)
            radial = sqrt(max(1.0 - y * y, 0.0))
            theta = golden_angle * idx
            direction = [radial * cos(theta), y, radial * sin(theta)]
        else:
            direction = [0.0, 0.0, 1.0]
        length = 1.0
    span = max(best_score - worst_score, 1e-6)
    # Closest comp sits at radius 1, the furthest shown at radius 3.
    radius = 1.0 + 2.0 * (best_score - score) / span
    return {
        axis: round(radius * value / length, 4)
        for (axis, _, _, _), value in zip(ORBIT_AXES, direction, strict=True)
    }


def shared_and_contrasting(
    anchor: dict[str, Any], candidate: dict[str, Any], *, limit: int = 3
) -> tuple[list[str], list[str]]:
    """Feature-level traits both players lean into, and their biggest gaps."""
    shared: list[tuple[str, float]] = []
    contrasting: list[tuple[str, float]] = []
    for name, label in SIMILARITY_TRAIT_LABELS.items():
        left = _to_float(anchor.get(f"norm_{name}"))
        right = _to_float(candidate.get(f"norm_{name}"))
        if left is None or right is None:
            continue
        if left > 0.25 and right > 0.25:
            shared.append((label, min(left, right) - abs(left - right) * 0.5))
        gap = abs(left - right)
        if gap >= 0.75:
            contrasting.append((label, gap))
    shared.sort(key=lambda item: item[1], reverse=True)
    contrasting.sort(key=lambda item: item[1], reverse=True)
    return (
        [label for label, strength in shared[:limit] if strength > 0],
        [label for label, _ in contrasting[:2]],
    )
