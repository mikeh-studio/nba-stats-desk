from __future__ import annotations

import json
from typing import Any

from google.api_core.exceptions import GoogleAPIError as BQAPIError
from google.api_core.exceptions import NotFound
from google.cloud import bigquery

from app.agent.execution import CURRENT
from app.agent.source_policy import get_source_policy
from app.repository._bq.base import BigQueryBaseMixin
from app.repository._constants import (
    SIMILARITY_FAMILY_LABELS,
    SIMILARITY_LENS_LABELS,
    SIMILARITY_LENSES,
    SIMILARITY_RESULT_LIMIT,
    STATE_FRESH,
    STATE_INSUFFICIENT_SAMPLE,
    STATE_UNAVAILABLE,
)
from app.repository._helpers import (
    _contrasting_similarity_traits,
    _guard_served_archetype_label,
    _guard_served_archetype_summary,
    _shared_similarity_traits,
    _similarity_state_from_sample_status,
    _split_display_list,
    _to_float,
    _to_int,
    build_headshot_url,
    build_player_initials,
)
from app.repository._similarity_math import (
    ORBIT_AXES,
    detect_feature_set,
    family_breakdown,
    orbit_position,
    rank_neighbors,
    similarity_score,
    unit_vector,
)

ORBIT_RESULT_LIMIT = 18
ORBIT_RESULT_MAX = 30
ROLE_SHIFT_LIST_LIMIT = 8


class BigQuerySimilarityMixin(BigQueryBaseMixin):
    def _read_season_similarity_rows(
        self, *, timeout_seconds=None
    ) -> list[dict[str, Any]]:
        # Run-level JSON repeats on every row; read it once elsewhere.
        sql = f"""
        SELECT
          * EXCEPT (model_evaluation_json)
        FROM {self._similarity_feature_table()}
        WHERE season = @season
          AND sample_status IN ('ready', 'limited_sample')
        """

        params = [
            bigquery.ScalarQueryParameter("season", "STRING", self.settings.season)
        ]
        if timeout_seconds is not None:
            return self._query(sql, params, timeout_seconds=timeout_seconds)
        return self._query(sql, params)

    def _fetch_season_similarity_rows(self, *, timeout_seconds=None):
        def read():
            return self._read_season_similarity_rows(timeout_seconds=timeout_seconds)

        try:
            if (
                CURRENT.get() is not None
                or get_source_policy(self.source_policy) is not None
            ):
                return read()
            return self._similarity_cohort.get(
                (self._similarity_feature_table(), self.settings.season), read
            )
        except BQAPIError:
            return None

    def _profile_model_version(self):
        table = self.client.get_table(
            self._similarity_feature_table().strip("`"), timeout=10
        )
        if table.table_type != "TABLE" or table.streaming_buffer is not None:
            return None
        if not table.etag or not table.modified:
            raise ValueError("Similarity model version unavailable")
        return self.settings.season, table.full_table_id, table.etag, table.modified

    def _build_profile_matches(self, rows):
        rows = [{**row, "player_id": int(row["player_id"])} for row in rows]
        features = detect_feature_set(rows)
        cards = {row["player_id"]: self._orbit_player(row) for row in rows}
        vectors = {row["player_id"]: unit_vector(row, features) for row in rows}
        matches = {}
        for anchor in rows:
            neighbors = []
            for row, _ in rank_neighbors(
                anchor, rows, features, limit=3, overall_vectors=vectors
            ):
                neighbors.append(
                    {
                        **cards[row["player_id"]],
                        "shared_traits": _shared_similarity_traits(anchor, row),
                        "contrasting_traits": _contrasting_similarity_traits(
                            anchor, row
                        ),
                    }
                )
            matches[anchor["player_id"]] = dict(
                player_id=anchor["player_id"],
                neighbors=neighbors,
                is_legacy_profile=features.is_legacy,
            )
        return matches

    def get_profile_matches(self, player_id: int):
        if (
            CURRENT.get() is not None
            or get_source_policy(self.source_policy) is not None
        ):
            return self.get_similarity_orbit(player_id, lens="overall", limit=3)
        empty = {"player_id": player_id, "neighbors": []}
        with self._profile_matches_lock:
            try:
                version = self._profile_model_check.get(
                    "version", self._profile_model_version
                )
            except NotFound:
                self._profile_matches = None
                return empty
            if version is None:
                return self.get_similarity_orbit(player_id, lens="overall", limit=3)
            if self._profile_matches is None or self._profile_matches[0] != version:
                try:
                    rows = self._read_season_similarity_rows(timeout_seconds=15)
                    matches = self._build_profile_matches(rows)
                    current_version = self._profile_model_version()
                except NotFound:
                    self._profile_model_check.discard("version")
                    self._profile_matches = None
                    return empty
                except Exception:
                    self._profile_model_check.discard("version")
                    raise
                if current_version != version:
                    self._profile_model_check.discard("version")
                    raise ValueError("Similarity model changed during preparation")
                self._profile_matches = version, matches
            return self._profile_matches[1].get(player_id, empty)

    def _fetch_similarity_anchor(self, player_id: int) -> dict[str, Any] | None:
        sql = f"""
        SELECT
          *
        FROM {self._similarity_feature_table()}
        WHERE season = @season
          AND player_id = @player_id
        LIMIT 1
        """
        try:
            rows = self._query(
                sql,
                [
                    bigquery.ScalarQueryParameter(
                        "season", "STRING", self.settings.season
                    ),
                    bigquery.ScalarQueryParameter("player_id", "INT64", player_id),
                ],
            )
        except BQAPIError:
            return None
        return rows[0] if rows else None

    def _get_similar_players(
        self,
        player_id: int,
        *,
        anchor: dict[str, Any] | None = None,
        limit: int = SIMILARITY_RESULT_LIMIT,
    ) -> tuple[str, str | None, list[dict[str, Any]]]:
        if anchor is None:
            anchor = self._fetch_similarity_anchor(player_id)
        if anchor is None:
            return STATE_UNAVAILABLE, "Similarity profile is unavailable.", []

        anchor_state = _similarity_state_from_sample_status(anchor.get("sample_status"))
        if anchor_state == STATE_INSUFFICIENT_SAMPLE:
            return (
                anchor_state,
                "Not enough games are available to generate similar players yet.",
                [],
            )

        candidates = self._fetch_season_similarity_rows()
        if candidates is None:
            return STATE_UNAVAILABLE, "Similarity profile is unavailable.", []
        feature_set = detect_feature_set([anchor, *candidates])
        rows = []
        for row, score in rank_neighbors(anchor, candidates, feature_set, limit=limit):
            rows.append({**row, "similarity_score": score})

        items: list[dict[str, Any]] = []
        for row in rows:
            shared_traits = _shared_similarity_traits(anchor, row)
            if not shared_traits:
                shared_traits = [
                    trait
                    for trait in _split_display_list(anchor.get("top_traits"))
                    if trait in _split_display_list(row.get("top_traits"))
                ][:3]
            items.append(
                {
                    "player_id": _to_int(row.get("player_id")),
                    "player_name": row.get("player_name"),
                    "team_abbr": row.get("team_abbr"),
                    "headshot_url": build_headshot_url(row.get("player_id")),
                    "player_initials": build_player_initials(row.get("player_name")),
                    "similarity_score": _to_float(row.get("similarity_score")),
                    "archetype_label": _guard_served_archetype_label(
                        row.get("archetype_label"), row
                    ),
                    "shared_traits": shared_traits,
                    "contrasting_traits": _contrasting_similarity_traits(anchor, row),
                }
            )

        if not items:
            return STATE_UNAVAILABLE, "No similar-player matches are available.", []
        return STATE_FRESH, None, items

    def _get_pair_similarity(
        self, player_a_id: int, player_b_id: int
    ) -> dict[str, Any]:
        player_a = self._fetch_similarity_anchor(player_a_id)
        player_b = self._fetch_similarity_anchor(player_b_id)
        if player_a is None or player_b is None:
            return {
                "state": STATE_UNAVAILABLE,
                "score": None,
                "summary": "Similarity profile is unavailable for at least one player.",
                "same_archetype": False,
                "archetype_labels": [],
                "shared_traits": [],
                "contrasting_traits": [],
            }

        state_a = _similarity_state_from_sample_status(player_a.get("sample_status"))
        state_b = _similarity_state_from_sample_status(player_b.get("sample_status"))
        if STATE_INSUFFICIENT_SAMPLE in (state_a, state_b):
            return {
                "state": STATE_INSUFFICIENT_SAMPLE,
                "score": None,
                "summary": "One player does not have enough games for a stable similarity read yet.",
                "same_archetype": False,
                "archetype_labels": [],
                "shared_traits": [],
                "contrasting_traits": [],
            }

        feature_set = detect_feature_set([player_a, player_b])
        score: float | None = similarity_score(
            unit_vector(player_a, feature_set), unit_vector(player_b, feature_set)
        )
        if score is None:
            return {
                "state": STATE_UNAVAILABLE,
                "score": None,
                "summary": "Similarity profile is unavailable for at least one player.",
                "same_archetype": False,
                "archetype_labels": [],
                "shared_traits": [],
                "contrasting_traits": [],
            }
        player_a_label = _guard_served_archetype_label(
            player_a.get("archetype_label"), player_a
        )
        player_b_label = _guard_served_archetype_label(
            player_b.get("archetype_label"), player_b
        )
        same_archetype = player_a_label is not None and player_a_label == player_b_label
        if same_archetype:
            summary = (
                f"Shared archetype: {player_a_label}. "
                f"Statistical Profile Similarity score is {score}."
            )
        else:
            summary = (
                f"Archetypes diverge: {player_a_label} vs "
                f"{player_b_label}. Statistical Profile Similarity score is {score}."
            )
        return {
            "state": STATE_FRESH,
            "score": score,
            "summary": summary,
            "same_archetype": same_archetype,
            "archetype_labels": [player_a_label, player_b_label],
            "shared_traits": _shared_similarity_traits(player_a, player_b),
            "contrasting_traits": _contrasting_similarity_traits(player_a, player_b),
        }

    def _parse_similarity_model_results(
        self, value: Any, source: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        if not value:
            return []
        try:
            parsed = json.loads(value) if isinstance(value, str) else value
        except (TypeError, ValueError):
            return []
        models = parsed.get("models") if isinstance(parsed, dict) else parsed
        if not isinstance(models, list):
            return []
        results: list[dict[str, Any]] = []
        for item in models:
            if not isinstance(item, dict):
                continue
            original_label = item.get("archetype_label")
            guarded_label = _guard_served_archetype_label(
                original_label, source or item
            )
            results.append(
                {
                    "model_key": item.get("model_key"),
                    "model_label": item.get("model_label"),
                    "description": item.get("description"),
                    "archetype_id": item.get("archetype_id"),
                    "archetype_label": guarded_label,
                    "base_archetype_label": self._base_archetype_label(guarded_label),
                    "cluster_confidence": _to_float(item.get("cluster_confidence")),
                    "top_traits": _split_display_list(item.get("top_traits")),
                    "contrasting_traits": _split_display_list(
                        item.get("contrasting_traits")
                    ),
                    "archetype_summary": _guard_served_archetype_summary(
                        item.get("archetype_summary"),
                        original_label=original_label,
                        guarded_label=guarded_label,
                    ),
                    "cluster_size": _to_int(item.get("cluster_size")),
                    "archetype_blend": self._parse_archetype_blend(
                        item.get("archetype_blend")
                    ),
                    "is_recommended": bool(item.get("is_recommended")),
                    "is_baseline": bool(item.get("is_baseline")),
                }
            )
        return results

    @staticmethod
    def _parse_archetype_blend(value: Any) -> list[dict[str, Any]]:
        if not isinstance(value, list):
            return []
        blend = []
        for item in value:
            if not isinstance(item, dict) or not item.get("label"):
                continue
            share = _to_float(item.get("share"))
            if share is None:
                continue
            blend.append({"label": str(item["label"]), "share": round(share, 3)})
        return blend

    @staticmethod
    def _parse_similarity_history(value: Any) -> dict[str, Any]:
        """Week-over-week context stored beside each player's model results."""
        empty: dict[str, Any] = {
            "previous": None,
            "role_shift": None,
            "neighbor_ids": [],
            "previous_neighbor_ids": [],
        }
        if not value:
            return empty
        try:
            parsed = json.loads(value) if isinstance(value, str) else value
        except (TypeError, ValueError):
            return empty
        history = parsed.get("history") if isinstance(parsed, dict) else None
        if not isinstance(history, dict):
            return empty
        previous = history.get("previous_projection")
        coords = (
            [_to_float(item) for item in previous]
            if isinstance(previous, list) and len(previous) == 3
            else None
        )
        return {
            "previous": (
                {"x": coords[0], "y": coords[1], "z": coords[2]}
                if coords and all(item is not None for item in coords)
                else None
            ),
            "role_shift": _to_float(history.get("role_shift")),
            "neighbor_ids": [
                player_id
                for player_id in (
                    _to_int(item) for item in history.get("neighbor_ids") or []
                )
                if player_id is not None
            ],
            "previous_neighbor_ids": [
                player_id
                for player_id in (
                    _to_int(item) for item in history.get("previous_neighbor_ids") or []
                )
                if player_id is not None
            ],
        }

    @staticmethod
    def _parse_similarity_model_evaluation(value: Any) -> dict[str, Any]:
        if not value:
            return {"recommended_model_key": None, "models": []}
        try:
            parsed = json.loads(value) if isinstance(value, str) else value
        except (TypeError, ValueError):
            return {"recommended_model_key": None, "models": []}
        if not isinstance(parsed, dict):
            return {"recommended_model_key": None, "models": []}
        models = []
        for item in parsed.get("models", []):
            if not isinstance(item, dict):
                continue
            models.append(
                {
                    "model_key": item.get("model_key"),
                    "model_label": item.get("model_label"),
                    "description": item.get("description"),
                    "score": _to_float(item.get("score")),
                    "silhouette": _to_float(item.get("silhouette")),
                    "balance_score": _to_float(item.get("balance_score")),
                    "coverage_score": _to_float(item.get("coverage_score")),
                    "cluster_count": _to_int(item.get("cluster_count")),
                    "unclassified_player_count": _to_int(
                        item.get("unclassified_player_count")
                    ),
                }
            )
        return {
            "recommended_model_key": parsed.get("recommended_model_key"),
            "baseline_model_key": parsed.get("baseline_model_key"),
            "models": models,
            "model_run": BigQuerySimilarityMixin._parse_model_run(
                parsed.get("model_run")
            ),
            "projection": BigQuerySimilarityMixin._parse_projection_meta(
                parsed.get("projection")
            ),
            "groups": BigQuerySimilarityMixin._parse_groups(parsed.get("groups")),
        }

    @staticmethod
    def _parse_model_run(value: Any) -> dict[str, Any] | None:
        if not isinstance(value, dict):
            return None
        keys = (
            "model_version",
            "feature_set_version",
            "trained_at_utc",
            "cadence",
            "cutoff_date",
            "data_through_date",
            "previous_cutoff_date",
            "next_update_date",
        )
        run: dict[str, Any] = {
            key: (str(value[key]) if value.get(key) is not None else None)
            for key in keys
        }
        run["refresh_weeks"] = _to_int(value.get("refresh_weeks"))
        run["player_count"] = _to_int(value.get("player_count"))
        run["has_previous_snapshot"] = bool(value.get("has_previous_snapshot"))
        return run

    @staticmethod
    def _parse_projection_meta(value: Any) -> dict[str, Any]:
        result: dict[str, Any] = {"quality": None, "compass": []}
        if not isinstance(value, dict):
            return result
        quality = value.get("quality")
        if isinstance(quality, dict):
            result["quality"] = {
                "neighbors": _to_int(quality.get("neighbors")),
                "trustworthiness": _to_float(quality.get("trustworthiness")),
                "neighbor_overlap": _to_float(quality.get("neighbor_overlap")),
            }
        for item in value.get("compass") or []:
            if not isinstance(item, dict):
                continue
            direction = item.get("direction")
            if not isinstance(direction, list) or len(direction) != 3:
                continue
            coords = [_to_float(entry) for entry in direction]
            if any(entry is None for entry in coords):
                continue
            result["compass"].append(
                {
                    "family": item.get("family"),
                    "label": item.get("label")
                    or SIMILARITY_FAMILY_LABELS.get(str(item.get("family")), ""),
                    "direction": coords,
                    "strength": _to_float(item.get("strength")),
                }
            )
        return result

    @staticmethod
    def _parse_groups(value: Any) -> dict[str, list[dict[str, Any]]]:
        if not isinstance(value, dict):
            return {}
        groups: dict[str, list[dict[str, Any]]] = {}
        for model_key, items in value.items():
            if not isinstance(items, list):
                continue
            parsed_items = []
            for item in items:
                if not isinstance(item, dict) or not item.get("label"):
                    continue
                defining = []
                for entry in item.get("defining") or []:
                    if not isinstance(entry, dict):
                        continue
                    defining.append(
                        {
                            "feature": entry.get("feature"),
                            "label": entry.get("label"),
                            "family": entry.get("family"),
                            "direction": entry.get("direction"),
                            "z": _to_float(entry.get("z")),
                            "low": _to_float(entry.get("low")),
                            "high": _to_float(entry.get("high")),
                            "unit": entry.get("unit") or "",
                        }
                    )
                parsed_items.append(
                    {
                        "label": str(item["label"]),
                        "player_count": _to_int(item.get("player_count")),
                        "defining": defining,
                    }
                )
            groups[str(model_key)] = parsed_items
        return groups

    def _decorate_similarity_map_row(self, row: dict[str, Any]) -> dict[str, Any]:
        model_assignments = self._parse_similarity_model_results(
            row.get("model_results_json"), row
        )
        original_archetype_label = row.get("archetype_label")
        guarded_archetype_label = _guard_served_archetype_label(
            original_archetype_label, row
        )
        if not model_assignments:
            model_assignments = [
                {
                    "model_key": row.get("active_model_key") or "active",
                    "model_label": "Active model",
                    "description": "Current published archetype assignment.",
                    "archetype_id": row.get("archetype_id"),
                    "archetype_label": guarded_archetype_label or "Unclassified",
                    "base_archetype_label": self._base_archetype_label(
                        guarded_archetype_label
                    ),
                    "cluster_confidence": _to_float(row.get("cluster_confidence")),
                    "top_traits": _split_display_list(row.get("top_traits")),
                    "contrasting_traits": [],
                    "archetype_summary": _guard_served_archetype_summary(
                        row.get("archetype_summary"),
                        original_label=original_archetype_label,
                        guarded_label=guarded_archetype_label,
                    ),
                    "cluster_size": None,
                    "is_recommended": True,
                    "is_baseline": True,
                }
            ]
        return {
            "player_id": _to_int(row.get("player_id")),
            "player_name": row.get("player_name"),
            "team_abbr": row.get("team_abbr"),
            "headshot_url": build_headshot_url(row.get("player_id")),
            "player_initials": build_player_initials(row.get("player_name")),
            "archetype_id": row.get("archetype_id"),
            "archetype_label": guarded_archetype_label or "Unclassified",
            "cluster_confidence": _to_float(row.get("cluster_confidence")),
            "top_traits": _split_display_list(row.get("top_traits")),
            "active_model_key": row.get("active_model_key"),
            "recommended_model_key": row.get("recommended_model_key"),
            "model_assignments": model_assignments,
            "games_sampled": _to_int(row.get("games_sampled")),
            "sample_status": row.get("sample_status"),
            "x": _to_float(row.get("proj_x")),
            "y": _to_float(row.get("proj_y")),
            "z": _to_float(row.get("proj_z")),
            "history": self._parse_similarity_history(row.get("model_results_json")),
        }

    @staticmethod
    def _parse_projection_axes(value: Any) -> list[dict[str, Any]]:
        """Decode the projection_axes JSON (axis variance + driving features)."""
        if not value:
            return []
        try:
            parsed = json.loads(value) if isinstance(value, str) else value
        except (TypeError, ValueError):
            return []
        if not isinstance(parsed, list):
            return []
        axes: list[dict[str, Any]] = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            axes.append(
                {
                    "key": item.get("key"),
                    "variance": _to_float(item.get("variance")),
                    "drivers": [str(d) for d in item.get("drivers", []) if d],
                    "positive_pole": [
                        str(d) for d in item.get("positive_pole", []) or [] if d
                    ],
                    "negative_pole": [
                        str(d) for d in item.get("negative_pole", []) or [] if d
                    ],
                }
            )
        return axes

    @staticmethod
    def _base_archetype_label(label: str | None) -> str:
        # archetype_label is per-player and granular (e.g. "Scoring Guard -
        # Scoring Volume / Recent Scoring"). The family before the first " - "
        # is what the map colors by, so summarize at that level.
        text = (label or "Unclassified").split(" - ", 1)[0].strip()
        return text or "Unclassified"

    @classmethod
    def _summarize_map_archetypes(
        cls, players: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        counts: dict[str, int] = {}
        for player in players:
            label = cls._base_archetype_label(player.get("archetype_label"))
            counts[label] = counts.get(label, 0) + 1
        return [
            {"archetype_label": label, "count": count}
            for label, count in sorted(
                counts.items(), key=lambda item: (-item[1], item[0])
            )
        ]

    @staticmethod
    def _similarity_model_options(
        players: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        options: dict[str, dict[str, Any]] = {}
        for player in players:
            for assignment in player.get("model_assignments", []):
                key = assignment.get("model_key")
                if not key or key in options:
                    continue
                options[key] = {
                    "model_key": key,
                    "model_label": assignment.get("model_label") or key,
                    "description": assignment.get("description"),
                    "is_recommended": bool(assignment.get("is_recommended")),
                    "is_baseline": bool(assignment.get("is_baseline")),
                }
        return list(options.values())

    def get_similarity_map(self) -> dict[str, Any]:
        """Read the precomputed 3D similarity projection for the season.

        Coordinates are a PCA map of the same vectors the cosine similarity
        uses; they are approximate. The per-player similarity score remains the
        source of truth and is surfaced on the player detail page.
        """
        sql = f"""
        SELECT
          * EXCEPT (model_evaluation_json)
        FROM {self._similarity_feature_table()}
        WHERE season = @season
          AND sample_status IN ('ready', 'limited_sample')
          AND proj_x IS NOT NULL
          AND proj_y IS NOT NULL
          AND proj_z IS NOT NULL
        ORDER BY archetype_label, player_name
        """
        try:
            rows = self._query(
                sql,
                [
                    bigquery.ScalarQueryParameter(
                        "season", "STRING", self.settings.season
                    )
                ],
            )
        except BQAPIError:
            return {
                "season": self.settings.season,
                "players": [],
                "archetypes": [],
                "models": [],
                "model_evaluation": {"recommended_model_key": None, "models": []},
                "axes": [],
                "model_run": None,
                "projection": {"quality": None, "compass": []},
                "groups": {},
                "role_shifts": [],
                "lenses": self._lens_options(),
            }

        players = [self._decorate_similarity_map_row(row) for row in rows]
        model_evaluation = self._parse_similarity_model_evaluation(
            self._fetch_model_evaluation_json() if rows else None
        )
        return {
            "season": self.settings.season,
            "players": players,
            "archetypes": self._summarize_map_archetypes(players),
            "models": self._similarity_model_options(players),
            "model_evaluation": {
                key: model_evaluation.get(key)
                for key in ("recommended_model_key", "baseline_model_key", "models")
            },
            "axes": self._fetch_projection_axes(),
            "model_run": model_evaluation.get("model_run"),
            "projection": model_evaluation.get("projection")
            or {"quality": None, "compass": []},
            "groups": model_evaluation.get("groups") or {},
            "role_shifts": self._largest_role_shifts(players),
            "lenses": self._lens_options(),
        }

    @staticmethod
    def _lens_options() -> list[dict[str, Any]]:
        return [
            {
                "key": key,
                "label": SIMILARITY_LENS_LABELS.get(key, key.title()),
                "families": list(families),
            }
            for key, families in SIMILARITY_LENSES.items()
        ]

    @staticmethod
    def _largest_role_shifts(players: list[dict[str, Any]]) -> list[dict[str, Any]]:
        moved = [
            player
            for player in players
            if (player.get("history") or {}).get("role_shift") is not None
            and player["history"]["role_shift"] > 0
        ]
        moved.sort(key=lambda player: player["history"]["role_shift"], reverse=True)
        return [
            {
                "player_id": player.get("player_id"),
                "player_name": player.get("player_name"),
                "team_abbr": player.get("team_abbr"),
                "headshot_url": player.get("headshot_url"),
                "player_initials": player.get("player_initials"),
                "archetype_label": player.get("archetype_label"),
                "role_shift": player["history"]["role_shift"],
            }
            for player in moved[:ROLE_SHIFT_LIST_LIMIT]
        ]

    def _fetch_model_evaluation_json(self) -> Any:
        """Run-level evaluation JSON (identical on every row) from one row."""
        sql = f"""
        SELECT model_evaluation_json
        FROM {self._similarity_feature_table()}
        WHERE season = @season
          AND model_evaluation_json IS NOT NULL
        LIMIT 1
        """
        try:
            rows = self._query(
                sql,
                [
                    bigquery.ScalarQueryParameter(
                        "season", "STRING", self.settings.season
                    )
                ],
            )
        except BQAPIError:
            return None
        return rows[0].get("model_evaluation_json") if rows else None

    def _fetch_projection_axes(self) -> list[dict[str, Any]]:
        """Read the projection axis annotations, if the column is present.

        Kept as a separate, guarded query so the map still loads players when
        the projection_axes column has not been published yet (e.g. before the
        first projection-aware pipeline run / backfill).
        """
        sql = f"""
        SELECT projection_axes
        FROM {self._similarity_feature_table()}
        WHERE season = @season
          AND projection_axes IS NOT NULL
        LIMIT 1
        """
        try:
            rows = self._query(
                sql,
                [
                    bigquery.ScalarQueryParameter(
                        "season", "STRING", self.settings.season
                    )
                ],
            )
        except BQAPIError:
            return []
        if not rows:
            return []
        return self._parse_projection_axes(rows[0].get("projection_axes"))

    def get_similarity_neighbors(
        self, player_id: int, *, limit: int = SIMILARITY_RESULT_LIMIT
    ) -> dict[str, Any]:
        """Return a player's true cosine-nearest neighbors for the map.

        These come from the served similarity scoring (distance on the
        normalized vectors), not from 3D proximity — so an edge can point to a
        player who sits visually far on the projection. That divergence is the
        honest signal the map is meant to surface.
        """
        anchor = self._fetch_similarity_anchor(player_id)
        if anchor is None:
            return {
                "state": STATE_UNAVAILABLE,
                "reason": "Similarity profile is unavailable.",
                "player_id": player_id,
                "player_name": None,
                "neighbors": [],
            }

        state, reason, items = self._get_similar_players(
            player_id, anchor=anchor, limit=limit
        )
        neighbors = [
            {
                "player_id": item.get("player_id"),
                "player_name": item.get("player_name"),
                "team_abbr": item.get("team_abbr"),
                "archetype_label": item.get("archetype_label"),
                "headshot_url": item.get("headshot_url"),
                "player_initials": item.get("player_initials"),
                "similarity_score": item.get("similarity_score"),
                "shared_traits": item.get("shared_traits", []),
            }
            for item in items
        ]
        return {
            "state": state,
            "reason": reason,
            "player_id": player_id,
            "player_name": anchor.get("player_name"),
            "neighbors": neighbors,
        }

    def _recommended_assignment(self, row: dict[str, Any]) -> dict[str, Any] | None:
        assignments = self._parse_similarity_model_results(
            row.get("model_results_json"), row
        )
        for assignment in assignments:
            if assignment.get("is_recommended"):
                return assignment
        return assignments[0] if assignments else None

    def _orbit_player(self, row: dict[str, Any]) -> dict[str, Any]:
        assignment = self._recommended_assignment(row) or {}
        return {
            "player_id": _to_int(row.get("player_id")),
            "player_name": row.get("player_name"),
            "team_abbr": row.get("team_abbr"),
            "headshot_url": build_headshot_url(row.get("player_id")),
            "player_initials": build_player_initials(row.get("player_name")),
            "archetype_label": _guard_served_archetype_label(
                row.get("archetype_label"), row
            ),
            "base_archetype_label": self._base_archetype_label(
                _guard_served_archetype_label(row.get("archetype_label"), row)
            ),
            "archetype_blend": assignment.get("archetype_blend", []),
            "games_sampled": _to_int(row.get("games_sampled")),
            "sample_status": row.get("sample_status"),
        }

    def get_similarity_orbit(
        self,
        player_id: int,
        *,
        lens: str = "overall",
        limit: int = ORBIT_RESULT_LIMIT,
    ) -> dict[str, Any]:
        """Player-centered comps ("Comp Orbit").

        Distance from the anchor encodes the actual similarity score for the
        chosen lens; direction encodes how each comp differs (more creation,
        heavier scoring load, bigger/interior). Each comp carries a per-family
        breakdown of where the two profiles match and differ.
        """
        lens_key = lens if lens in SIMILARITY_LENSES else "overall"
        limit = max(1, min(int(limit), ORBIT_RESULT_MAX))
        base: dict[str, Any] = {
            "player_id": player_id,
            "lens": lens_key,
            "lenses": self._lens_options(),
            "axes": [
                {"axis": axis, "negative": negative, "positive": positive}
                for axis, _, negative, positive in ORBIT_AXES
            ],
            "anchor": None,
            "neighbors": [],
            "dropped": [],
            "has_history": False,
            "is_legacy_profile": False,
        }
        rows = self._fetch_season_similarity_rows()
        if rows is None:
            return {
                **base,
                "state": STATE_UNAVAILABLE,
                "reason": "Similarity profile is unavailable.",
            }
        anchor = next(
            (row for row in rows if _to_int(row.get("player_id")) == player_id), None
        )
        if anchor is None:
            anchor = self._fetch_similarity_anchor(player_id)
        if anchor is None:
            return {
                **base,
                "state": STATE_UNAVAILABLE,
                "reason": "Similarity profile is unavailable.",
            }
        base["anchor"] = self._orbit_player(anchor)
        if (
            _similarity_state_from_sample_status(anchor.get("sample_status"))
            == STATE_INSUFFICIENT_SAMPLE
        ):
            return {
                **base,
                "state": STATE_INSUFFICIENT_SAMPLE,
                "reason": "Not enough games are available to generate similar players yet.",
            }

        history = self._parse_similarity_history(anchor.get("model_results_json"))
        previous_ids = history["previous_neighbor_ids"]
        has_history = bool(previous_ids) and lens_key == "overall"
        feature_set = detect_feature_set(rows)
        ranked_pool = rank_neighbors(
            anchor,
            rows,
            feature_set,
            limit=max(limit, len(previous_ids)) if has_history else limit,
            lens=lens_key,
        )
        ranked = ranked_pool[:limit]
        if not ranked:
            return {
                **base,
                "state": STATE_UNAVAILABLE,
                "reason": "No similar-player matches are available.",
            }
        best = ranked[0][1]
        worst = ranked[-1][1]
        current_top = [
            _to_int(row.get("player_id")) for row, _ in ranked_pool[: len(previous_ids)]
        ]
        neighbors = []
        for rank, (row, score) in enumerate(ranked, start=1):
            breakdown = family_breakdown(anchor, row, feature_set)
            row_id = _to_int(row.get("player_id"))
            neighbors.append(
                {
                    **self._orbit_player(row),
                    "rank": rank,
                    "similarity_score": score,
                    "position": orbit_position(
                        breakdown,
                        score,
                        best_score=best,
                        worst_score=worst,
                        rank=rank,
                        total=len(ranked),
                    ),
                    "breakdown": breakdown,
                    "shared_traits": _shared_similarity_traits(anchor, row),
                    "contrasting_traits": _contrasting_similarity_traits(anchor, row),
                    "is_new_this_week": has_history
                    and row_id in current_top
                    and row_id not in previous_ids,
                }
            )
        names = {_to_int(row.get("player_id")): row.get("player_name") for row in rows}
        dropped = (
            [
                {"player_id": pid, "player_name": names.get(pid)}
                for pid in previous_ids
                if pid not in current_top and pid in names
            ]
            if has_history
            else []
        )
        return {
            **base,
            "state": STATE_FRESH,
            "reason": None,
            "neighbors": neighbors,
            "dropped": dropped,
            "has_history": has_history,
            "is_legacy_profile": feature_set.is_legacy,
            # Legacy rows are ranked on the overall vector and placed by rank,
            # so report that lens and no measured direction guides.
            **({"lens": "overall", "axes": []} if feature_set.is_legacy else {}),
        }

    def get_similarity_role_shifts(self, *, limit: int = 1) -> list[dict[str, Any]]:
        """Players whose style moved most since the previous weekly update."""
        sql = f"""
        SELECT
          player_id,
          player_name,
          team_abbr,
          position,
          height_inches,
          weight_lbs,
          wingspan_inches,
          archetype_label,
          SAFE_CAST(
            JSON_VALUE(model_results_json, '$.history.role_shift') AS FLOAT64
          ) AS role_shift
        FROM {self._similarity_feature_table()}
        WHERE season = @season
          AND sample_status IN ('ready', 'limited_sample')
          AND JSON_VALUE(model_results_json, '$.history.role_shift') IS NOT NULL
          AND SAFE_CAST(JSON_VALUE(model_results_json, '$.history.role_shift') AS FLOAT64) > 0
        ORDER BY role_shift DESC, player_name
        LIMIT @limit
        """
        try:
            rows = self._query(
                sql,
                [
                    bigquery.ScalarQueryParameter(
                        "season", "STRING", self.settings.season
                    ),
                    bigquery.ScalarQueryParameter("limit", "INT64", max(1, limit)),
                ],
            )
        except BQAPIError:
            return []
        return [
            {
                "player_id": _to_int(row.get("player_id")),
                "player_name": row.get("player_name"),
                "team_abbr": row.get("team_abbr"),
                "archetype_label": _guard_served_archetype_label(
                    row.get("archetype_label"), row
                ),
                "role_shift": _to_float(row.get("role_shift")),
            }
            for row in rows
            if (_to_float(row.get("role_shift")) or 0.0) > 0
        ]
