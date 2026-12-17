"""Two-player scorecards from the same governed player-game evidence."""

from __future__ import annotations

import re
from datetime import date

from app.agent.execution import timed
from app.agent.performance_overview import (
    METRICS,
    build_overview,
    overview_scope,
    resolve_overview_player,
)
from app.agent.semantics import (
    PLAYOFF_ROUND_LABELS,
    SemanticError,
    aggregate,
    load_contract,
)
from app.seasons import coverage_bounds, season_bounds

COMPARISON_SECTIONS = (
    (
        "shooting_efficiency",
        "Shooting efficiency",
        ("fg_pct", "fg3_pct", "ft_pct", "efg_pct", "ts_pct"),
        "Percentages use total makes and attempts. Differences are percentage points. TS% uses the 0.44 free-throw approximation.",
    ),
    (
        "ball_security",
        "Ball security",
        ("tov", "ast", "min"),
        "Read turnovers alongside assists and minutes. A lower turnover average alone does not establish better playmaking.",
    ),
    (
        "per36_production",
        "Per-36 production",
        ("pts_per36", "ast_per36"),
        "Rates use 36 times total production divided by total minutes. They describe production rate, not projected output or isolated impact.",
    ),
)


def additional_comparisons(summaries, names):
    contract = load_contract()
    by_key = [
        {m["key"]: m for m in s["semantic_evidence"]["metrics"]} for s in summaries
    ]
    sections = []
    for key, title, keys, description in COMPARISON_SECTIONS:
        rows = []
        for metric_key in keys:
            left, right = (side[metric_key] for side in by_key)
            metric = contract.metric(metric_key)
            unit = left.get("unit", "per game")
            difference_unit = "percentage points" if metric.unit == "ratio" else unit
            complete = all(
                m["value"] is not None and not m["missing_component_games"]
                for m in (left, right)
            )
            delta = left["value"] - right["value"] if complete else None
            label = (
                "Turnovers"
                if metric_key == "tov"
                else "Assists"
                if metric_key == "ast"
                else "Minutes"
                if metric_key == "min"
                else metric.label
            )
            comparison = (
                "Comparison withheld: incomplete inputs or no valid denominator"
            )
            if delta is not None:
                if abs(delta) < 0.005:
                    comparison = (
                        "Tied" if delta == 0 else "Similar at displayed precision"
                    )
                elif metric_key == "min":
                    comparison = f"{names[0 if delta > 0 else 1]} plays {abs(delta):.2f} more minutes per game"
                else:
                    higher = metric.direction != "lower"
                    side = 0 if (delta > 0) == higher else 1
                    comparison = f"{names[side]} is {'higher' if higher else 'lower'} by {abs(delta):.2f} {difference_unit}"
            rows.append(
                {
                    "key": metric_key,
                    "label": label,
                    "left": left,
                    "right": right,
                    "delta": delta,
                    "unit": unit,
                    "difference_unit": difference_unit,
                    "direction": metric.direction,
                    "comparison": comparison,
                }
            )
        sections.append(
            {"key": key, "title": title, "description": description, "metrics": rows}
        )
    return sections


EVALUATIVE = (
    r"\b(?:better|best|more\s+(?:productive|effective|valuable|impactful)|"
    r"(?:the\s+)?better\s+(?:season|year|player))\b"
)
SIDE = r"[^,:;?]+?"


def evaluative_sides(text):
    """Two named players with no statistic: "who was better, A or B?".

    Statistic-specific wording ("who scored more, A or B") is left to the
    metric planner; an unnamed "better" gets the full shared scorecard.
    """
    from app.agent.scope_policy import has_specific_metric

    if not re.search(EVALUATIVE, text, re.I) or has_specific_metric(text):
        return None
    text = text.strip().rstrip("?.! ")
    patterns = (
        # Who played better last season: A or B / Who's better, A or B
        rf"^(?:who|which(?:\s+player)?)\b[^:,;?]*{EVALUATIVE}[^:,;?]*[:,;-]\s*(?P<a>{SIDE})\s+or\s+(?P<b>{SIDE})$",
        # Who was better between A and B / Who played better: A and B
        rf"^(?:who|which(?:\s+player)?)\b[^:,;?]*{EVALUATIVE}[^:,;?]*?(?:\bbetween\b|[:;-])\s*(?P<a>{SIDE})\s+(?:and|or)\s+(?P<b>{SIDE})$",
        # A or B: who played better
        rf"^(?P<a>{SIDE})\s+or\s+(?P<b>{SIDE})\s*[:,;?-]+\s*(?:who|which)\b.*{EVALUATIVE}",
        # Is A better than B / Was A better than B last season
        r"^(?:is|was|has)\s+(?P<a>.+?)\s+(?:been\s+)?better\s+than\s+(?P<b>.+)$",
    )
    for pattern in patterns:
        match = re.match(pattern, text, re.I)
        if match:
            return [match["a"].strip(), match["b"].strip()]
    return None


def comparison_sides(question):
    from app.agent.game_filters import extract_game_filters
    from app.agent.overview_positions import strip_peer_clause
    from app.agent.scope_policy import COLLECTIVE_MATCHUP, COLLECTIVE_OPPONENT

    try:
        question = extract_game_filters(question).cleaned_question
    except SemanticError:
        return None  # Preserve the semantic guard's exact predicate refusal.
    original = strip_peer_clause(question.split("\nClarification:", 1)[0])
    original = original.split("\nSelected player:", 1)[0]
    if "\nCurrent question:" in original:
        return None  # Do not reinterpret an arbitrary follow-up as the old question.
    original = re.sub(COLLECTIVE_MATCHUP, " ", original, flags=re.I)
    parts = re.split(r"\s+v(?:s\.?|ersus)\s+", original, flags=re.I)
    if len(parts) != 2:
        match = re.match(r"\s*compare\s+(.+?)\s+(?:and|with|to)\s+(.+)", original, re.I)
        if match:
            parts = list(match.groups())
        else:
            cue = re.search(r"\bcompar(?:e[sd]?|ing)\s+(?:to|with)\s+", original, re.I)
            if cue and original[: cue.start()].strip():
                parts = [original[: cue.start()], original[cue.end() :]]
            else:
                parts = evaluative_sides(original)
                if parts is None:
                    return None
    # A dated month is a period comparison, not a second player identity.
    from app.agent.overview_calendar import MONTH_PATTERN

    if re.match(r"\s*(?:in\s+)?" + MONTH_PATTERN, parts[1], re.I):
        return None
    if re.match(r"\s*(?:from\s+)?20\d{2}-\d{2}-\d{2}\b", parts[1], re.I):
        return None
    if re.match(r"\s*" + COLLECTIVE_OPPONENT, parts[1], re.I):
        return None
    # A baseline is not a second player, regardless of comparison wording.
    if re.match(
        r"\s*(?:(?:the|his|her|their|its|an?)\s+)?(?:prior|previous|last|past|this|current|career|league|average player|best season|rookie season|year ago|regular season|playoffs?|postseason|home|away|road|before|after|20\d{2})\b",
        parts[1],
        re.I,
    ):
        return None
    return parts


def comparison_scope(question, season, today=None, *, playoff_round=None):
    from app.agent.game_filters import extract_game_filters

    extracted = extract_game_filters(question)
    question = extracted.cleaned_question
    from app.agent.scope_policy import playoff_round_planning_question

    guard_question = (
        playoff_round_planning_question(question) if playoff_round else question
    )
    # Never silently turn round, clutch, per-minute or last-N-game requests into
    # a whole-season average. Those need their own governed scope.
    if re.search(
        r"\b(round|finals?|clutch|home|away|wins?|losses|against|opponent|before|after|per\s+(?:36|48|100)|last\s+\d+\s+games?)\b",
        guard_question,
        re.I,
    ):
        raise SemanticError(
            "clarification_required",
            "This scorecard supports a shared date range and regular season, playoffs, or both. Please restate the comparison with that scope.",
        )
    playoff_year = re.search(
        r"\b(20\d{2})\s+(?:playoffs?|postseason)\b", question, re.I
    )
    if playoff_year:
        year = int(playoff_year[1])
        question += f" {year - 1}-{str(year)[-2:]}"
    scope = overview_scope(question, season, today, playoff_round=playoff_round)
    scope.update(extracted.query_fields)
    scope["seasons"] = [
        s
        for s in scope["seasons"]
        if season_bounds(s)[0] <= scope["end"] and season_bounds(s)[1] >= scope["start"]
    ]
    return scope


def requested_section(question, contract, games, names):
    """Compute explicit pooled rates and totals on each side's selected game IDs."""
    from app.agent.catalog import load_semantic_catalog
    from app.agent.scope_policy import explicit_aggregation, explicit_metric_mentions

    normalized = re.sub(r"\b3[ -]?point", "three point", question, flags=re.I)
    normalized = re.sub(
        r"\bthree[ -]pointers? made\b|\bthree[ -]point (?:field goals )?made\b",
        "3pm",
        normalized,
        flags=re.I,
    )
    normalized = re.sub(
        r"\bthree[ -]pointers? attempted\b|\bthree[ -]point field goals attempted\b",
        "3pa",
        normalized,
        flags=re.I,
    )
    keys = explicit_metric_mentions(normalized)
    mode = explicit_aggregation(normalized)
    if mode == "total":
        # Demand an exact named total. A partial alias like "point" inside
        # "two-point attempts" must never become a points comparison.
        trailing = re.search(r"\b(?:in\s+total|totals)\b", normalized, re.I)
        if trailing:
            # Resolve the full phrase after a player or comparison cue. Matching
            # only its last word would turn "paint points" into ordinary PTS.
            boundaries = [re.escape(name) for name in names] + [
                "compare",
                "by",
                "their",
            ]
            text = re.split(
                r"\b(?:" + "|".join(boundaries) + r")\b",
                normalized[: trailing.start()],
                flags=re.I,
            )[-1].strip(" ,")
            if not keys and text.casefold() in {
                "",
                "season",
                "regular season",
                "playoff",
            }:
                return None
        else:
            phrase = re.search(
                r"\b(?:total|sum of) (.+?)(?=\s+(?:for|in|from|during|over|between|this|last|through|on)\b|[.?!,]|$)",
                normalized,
                re.I,
            )
            text = phrase[1] if phrase else ""
        selected = load_semantic_catalog().resolve_metric(text)
        if selected is None or keys != {selected.key}:
            raise SemanticError(
                "clarification_required",
                "Specify one total, such as total points or total three-point attempts.",
            )
    requested = [contract.metrics[k] for k in sorted(keys) if k in contract.metrics]
    rates = [m for m in requested if m.denominator and "game_log" not in m.operations]
    if not rates and mode != "total":
        return None
    if (
        len(requested) != 1
        or (rates and (mode or "compare" not in rates[0].operations))
        or (not rates and "total" not in requested[0].aggregations)
    ):
        raise SemanticError(
            "clarification_required",
            "Choose one supported total or pooled rate for this comparison.",
        )
    metric = requested[0]
    unit = (
        "percent"
        if metric.unit == "ratio"
        else "total"
        if not rates
        else metric.label.lower()
    )
    label = metric.label if rates else f"Total {metric.label}"
    decimals = 0 if not rates and metric.unit in {"count", "games"} else metric.decimals
    sides = []
    display = []
    for name, rows in zip(names, games):
        summary = aggregate(rows, metric, "ratio" if rates else "total")
        value = summary["display_value"]
        complete = value is not None and not summary["missing_component_games"]
        sides.append(
            {
                **summary,
                "raw_value": summary["value"],
                "value": value if complete else None,
                "requested_decimals": decimals,
            }
        )
        shown = (
            (f"{value:.{decimals}f}" + ("%" if unit == "percent" else ""))
            if complete
            else "unavailable"
        )
        display.append(
            f"{name} {shown} ({summary['valid_games']} of {summary['observed_games']} games)"
        )
    detail = dict(
        key="requested_" + metric.key,
        metric_key=metric.key,
        version=metric.version,
        label=label,
        unit=unit,
        left=sides[0],
        right=sides[1],
        comparison="Same scope"
        if all(s["value"] is not None for s in sides)
        else "Comparison withheld due to incomplete inputs or an undefined value",
    )
    return dict(
        key="requested",
        title="Requested metric",
        description=label + " • " + " vs ".join(display),
        metrics=[detail],
    )


@timed("comparison")
def build_comparison(question, evidence, players, scope, selected=None, choices=None):
    from app.agent.game_filters import (
        extract_game_filters,
        filter_description,
        filter_question,
    )

    question = extract_game_filters(question).cleaned_question
    sides = comparison_sides(question)
    if not sides:
        raise SemanticError(
            "clarification_required", "Name two players separated by vs."
        )
    resolved = []
    name_notes, name_resolutions = [], []
    choices = dict(choices or {})
    reply = question.partition("\nClarification:")[2]
    for index, side in enumerate(sides):
        from app.agent.name_matching import match_name_question

        candidates = resolve_overview_player(side, players, evidence.rows)
        name_match = match_name_question(side, players) if not candidates else None
        if name_match and name_match["status"] == "ok":
            candidates = name_match["matches"]
        if str(index) in choices:
            candidates = resolve_overview_player(
                side, players, evidence.rows, {"player_id": choices[str(index)]}
            )
        if len(candidates) != 1:
            narrowed = resolve_overview_player(
                side + ("\nClarification: " + reply if reply else ""),
                players,
                evidence.rows,
                selected,
            )
            if len(narrowed) == 1:
                candidates = narrowed
                selected = None
                reply = ""
        if len(candidates) != 1:
            suggestions = name_match["matches"] if name_match else []
            return {
                "status": name_match["status"]
                if name_match and name_match["status"] != "ok"
                else "clarification_required",
                "answer": (
                    name_match.get(
                        "message",
                        "The previous player selection is no longer available. Please confirm the intended player.",
                    )
                    if name_match
                    else "More than one player matches that name. Select a player or provide their full name and team."
                ),
                "assumptions": [],
                "tables": [],
                "charts": [],
                "followups": [],
                "player_profile": None,
                "semantic_evidence": None,
                "metric_definitions": [],
                "comparison_choices": choices,
                "clarification_options": [
                    {**p, "label": p["player_name"]} for p in candidates or suggestions
                ],
            }
        resolved.append(candidates[0])
        if (
            name_match
            and name_match.get("notice")
            and candidates[0]["player_id"] == name_match["resolution"]["player_id"]
        ):
            name_notes.append(name_match["notice"])
            name_resolutions.append(name_match["resolution"])
        choices[str(index)] = candidates[0]["player_id"]
    if resolved[0]["player_id"] == resolved[1]["player_id"]:
        raise SemanticError(
            "clarification_required", "Please choose two different players."
        )

    summaries = [
        build_overview(p["player_name"], evidence, players, scope, p, interactive=False)
        for p in resolved
    ]
    # A shared window can end before the first playoff game. Include only
    # intersecting phases, as in each overview's source coverage check.
    through_dates = []
    for season in scope["seasons"]:
        for phase in scope["phases"]:
            first, last = coverage_bounds(season, phase)
            if first <= scope["end"] and last >= scope["start"]:
                through = evidence.data_through.get((season, phase))
                if not through:
                    raise SemanticError(
                        "unsupported_coverage",
                        f"Missing {season} {phase} source coverage.",
                    )
                through_dates.append(through)
    if not through_dates:
        raise SemanticError(
            "unsupported_coverage", "No phase coverage for these dates."
        )
    contract = load_contract()
    games = []
    profiles = []
    for player, summary in zip(resolved, summaries):
        player_evidence = summary["semantic_evidence"]
        selected_games = set(player_evidence["game_ids"])
        rows = [
            r
            for r in evidence.rows
            if r["player_id"] == player["player_id"]
            and r["game_id"] in selected_games
            and r["season_type"] in scope["phases"]
            and scope["start"]
            <= date.fromisoformat(str(r["game_date"]))
            <= scope["end"]
        ]
        games.append(rows)
        minutes = aggregate(rows, contract.metric("min"), "total")
        complete = bool(rows) and not minutes["missing_component_games"]
        profiles.append(
            {
                **summary["player_profile"],
                "first": player_evidence["scope"]["start"],
                "last": player_evidence["scope"]["end"],
                "minutes": minutes["value"] if complete else None,
                "minutes_per_game": minutes["value"] / len(rows) if complete else None,
            }
        )
    metrics = []
    comparison_keys = {key for key, _ in METRICS}
    for left, right in zip(*(s["semantic_evidence"]["metrics"] for s in summaries)):
        # The comparison scorecard is per-game production, not overview context.
        if left["key"] not in comparison_keys:
            continue
        complete = all(
            m["value"] is not None and not m["missing_component_games"]
            for m in (left, right)
        )
        delta = left["value"] - right["value"] if complete else None
        metrics.append(
            {
                "key": left["key"],
                "label": left["label"],
                "left": left,
                "right": right,
                "delta": delta,
            }
        )
    names = [p["player_name"] for p in resolved]
    sections = additional_comparisons(summaries, names)
    higher = [
        [
            m["label"].lower()
            for m in metrics
            if m["delta"] is not None and (m["delta"] > 0 if i == 0 else m["delta"] < 0)
        ]
        for i in (0, 1)
    ]
    paragraphs = [
        "; ".join(
            f"{name} has higher per-game {', '.join(stats)}"
            for name, stats in zip(names, higher)
            if stats
        )
        + "."
        if any(higher)
        else "The available core averages do not separate these players.",
        "These box-score differences do not establish an overall winner. Playing time, roles, teammates and opponents affect the comparison.",
    ]
    summary_keys = {
        "shooting_efficiency": ("ts_pct",),
        "ball_security": ("tov",),
        "per36_production": ("pts_per36", "ast_per36"),
    }
    for section in sections:
        takeaways = [
            f"{m['label']}: {m['comparison']}"
            for m in section["metrics"]
            if m["key"] in summary_keys[section["key"]]
        ]
        paragraphs.insert(
            -1,
            section["title"]
            + ". "
            + "; ".join(takeaways)
            + ". "
            + section["description"],
        )
    requested = requested_section(question, contract, games, names)
    if requested:
        sections.insert(0, requested)
        paragraphs.insert(0, requested["description"])
    if any(s["status"] == "no_observations" for s in summaries):
        paragraphs.insert(
            0,
            "At least one player has no recorded appearances in this scope; missing results are not zero.",
        )
    # Optional impact measures stay absent until a verified matching-scope source is connected.
    impact = []
    phase_label = (
        PLAYOFF_ROUND_LABELS[scope["playoff_round"]]
        if scope.get("playoff_round")
        else " + ".join(scope["phases"])
    )
    canonical = f"{names[0]} vs {names[1]} from {scope['start']} through {scope['end']} ({phase_label})"
    shared_scope = canonical
    if requested:
        detail = requested["metrics"][0]
        canonical += " by " + (
            ("total " if detail["unit"] == "total" else "")
            + contract.metric(detail["metric_key"]).label
        )
    if note := filter_question(scope):
        canonical += " " + note
        shared_scope += " " + note
    return {
        "status": "ok"
        if all(s["status"] == "ok" for s in summaries)
        else "no_observations",
        "answer": "\n\n".join(name_notes + paragraphs),
        "scope_assumptions": name_notes,
        "name_resolutions": name_resolutions,
        "player_profile": None,
        "player_profiles": profiles,
        "clarification_options": [],
        "tables": [{"title": "Player comparison", "columns": [], "rows": []}],
        "charts": [],
        "followups": [
            shared_scope + ". Compare points.",
            shared_scope + ". Compare assists.",
        ],
        "metric_definitions": summaries[0]["metric_definitions"],
        "assumptions": [
            f"Shared dates: {scope['start']} through {scope['end']}; {' + '.join(scope['phases'])}.",
            f"Percentiles use all eligible players in these dates and phases, minimum {contract.min_games} games and complete data per metric. They are not head-to-head win probabilities.",
            "Missing components withhold comparison edges and percentiles. Partial averages show their valid-game sample.",
            f"Source: {evidence.source}; snapshot {evidence.snapshot_id}. Warehouse coverage is not independent proof of complete NBA coverage.",
            "Comparisons describe recorded box-score production, not isolated player impact.",
            "Additional sections retain each metric's valid/observed appearances. Partial inputs suppress differences. Shooting rates use aggregate attempts, not averaged game percentages; per-36 rates use total minutes.",
            *(
                [f"Playoff round: {PLAYOFF_ROUND_LABELS[scope['playoff_round']]}."]
                if scope.get("playoff_round")
                else []
            ),
            *([filter_description(scope)] if filter_description(scope) else []),
        ],
        "semantic_evidence": {
            "kind": "player_comparison",
            "scope": {
                k: str(v) if isinstance(v, date) else v
                for k, v in scope.items()
                if not k.startswith("previous")
            },
            "metrics": metrics,
            "comparison_sections": sections,
            "impact": impact,
            "paragraphs": paragraphs,
            "min_games": contract.min_games,
            "source": evidence.source,
            "snapshot_id": evidence.snapshot_id,
            "data_through": max(through_dates),
            "context_question": canonical,
            "preferred_metric": next(
                (
                    key
                    for key, label in (
                        ("ast", "assists"),
                        ("reb", "rebounds"),
                        ("stl", "steals"),
                        ("blk", "blocks"),
                    )
                    if re.search(r"\b" + label + r"\b", question, re.I)
                ),
                "pts",
            ),
        },
    }
