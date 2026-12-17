"""Bounded analyst and agent requests over governed player appearances."""

import hashlib
import json
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.agent import shots
from app.agent.catalog import load_semantic_catalog
from app.agent.semantics import Query, SemanticError, _number, load_contract, run_query
from app.seasons import DEFAULT_SEASON, SEASONS, season_bounds


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    player_id: int = Field(gt=0, strict=True)
    season: str
    phase: Literal["Regular Season", "Playoffs"] = "Regular Season"
    first: date | None = None
    last: date | None = None

    @model_validator(mode="after")
    def validate_dates(self):
        if self.season not in SEASONS or bool(self.first) != bool(self.last):
            raise ValueError("Supply one supported season and a complete date range")
        start, end = season_bounds(self.season)
        if self.first and self.last and not start <= self.first <= self.last <= end:
            raise ValueError("Dates outside season")
        return self


class MetricRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: str = Field(max_length=64)
    aggregation: Literal["average", "total", "ratio"] | None = None
    scope: Scope
    baseline: Scope | None = None


def dictionary(search=""):
    labels = load_semantic_catalog()
    extra = (
        [shots.DEFINITION]
        if search.casefold() in (shots.KEY + " " + shots.DEFINITION["label"]).casefold()
        else []
    )
    return extra + [
        dict(
            m.public(),
            aliases=list(label.aliases),
            description=label.description,
            version=m.version,
            decimals=m.decimals,
            scale=100 if m.unit == "ratio" else 1,
            availability="requires_scope_check",
        )
        for key, m in load_contract().metrics.items()
        for label in [labels.metrics[key]]
        if search.casefold() in " ".join((key, m.label, *label.aliases)).casefold()
    ]


def execute(request: MetricRequest, resolve):
    """Resolver returns evidence and a final authority check, never a user relation."""
    if request.metric == shots.KEY:
        shot_scope = request.scope
        if (
            request.baseline
            or shot_scope.first
            or shot_scope.last
            or request.aggregation not in (None, "ratio")
        ):
            raise SemanticError(
                "unsupported_scope", "Shot windows use exactly ten appearances"
            )
        checks = []

        def load_shots():
            evidence, check = resolve(shot_scope)
            checks.append(check)
            return evidence

        row = shots.query(
            shot_scope.season, shot_scope.phase, load_shots, pid=shot_scope.player_id
        )
        for check in checks:
            check()
        return dict(
            metric=shots.DEFINITION,
            status=row["status"],
            results=[row],
            version=1,
            aggregation="ratio",
        )
    metric = load_contract().metric(request.metric)
    aggregation = request.aggregation or (
        "ratio" if metric.denominator else metric.aggregations[0]
    )
    results = []
    checks = []
    for scope in (request.scope, request.baseline):
        if scope is None:
            continue
        q = Query(
            metric.key,
            scope.season,
            aggregation,
            season_type=scope.phase,
            player_id=scope.player_id,
            window="date_range" if scope.first else "season_to_date",
            start_date=str(scope.first) if scope.first else None,
            as_of=str(scope.last) if scope.last else None,
        )
        q.validate(metric)
        side = scope.model_dump(mode="json")
        try:
            evidence, check = resolve(scope)
            checks.append(check)
            through = evidence.data_through.get((scope.season, scope.phase))
            if not through or (scope.last and str(scope.last) > through):
                raise SemanticError("unsupported_coverage", "Outside coverage")
            if scope.first and scope.season != DEFAULT_SEASON:
                # Archive bounds apply to the whole phase, never a player's debut.
                # Current releases have their own verified window in the resolver.
                first_game = min(
                    (
                        str(r["game_date"])
                        for r in evidence.rows
                        if (r["season"], r["season_type"])
                        == (scope.season, scope.phase)
                    ),
                    default=None,
                )
                if not first_game or str(scope.first) < first_game:
                    raise SemanticError(
                        "unsupported_coverage", "Before archive coverage"
                    )
            answer = run_query(evidence, q)
            if not answer["rows"]:
                raise SemanticError("no_observations", "No appearances")
            row = answer["rows"][0]
            ids = sorted(row["game_ids"])
            valid = sorted(
                r["game_id"]
                for r in evidence.rows
                if r["player_id"] == scope.player_id
                and r["season"] == scope.season
                and r["season_type"] == scope.phase
                and r["game_id"] in ids
                and all(_number(r.get(c)) is not None for c in metric.components)
            )

            def digest(items):
                return hashlib.sha256(
                    json.dumps(items, separators=(",", ":")).encode()
                ).hexdigest()

            side.update(
                {
                    k: row[k]
                    for k in (
                        "status",
                        "components",
                        "numerator",
                        "denominator",
                        "value",
                        "display_value",
                        "valid_games",
                        "observed_games",
                        "missing_component_games",
                    )
                }
            )
            side.update(
                release_id=evidence.snapshot_id,
                data_through=through,
                observed_digest=digest(ids),
                valid_digest=digest(valid),
                display=None
                if row["display_value"] is None
                else f"{row['display_value']:.{metric.decimals}f}"
                + ("%" if metric.unit == "ratio" else ""),
            )
        except SemanticError as error:
            side.update(status="unavailable", reason=error.code)
        results.append(side)
    for check in checks:
        check()
    complete = all(r["status"] == "ok" for r in results)
    return dict(
        metric=metric.public(),
        version=metric.version,
        aggregation=aggregation,
        status=results[0]["status"]
        if len(results) == 1
        else "ok"
        if complete
        else "unavailable",
        difference=results[0]["value"] - results[1]["value"]
        if complete and len(results) == 2
        else None,
        results=results,
    )
