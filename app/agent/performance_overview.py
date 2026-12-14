"""Source-backed player overviews sharing explicit metric samples and one scope."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta

from app.agent.clock import today as semantic_today
from app.agent.context_metrics import context_metrics
from app.agent.execution import timed
from app.agent.overview_calendar import MONTH_PATTERN, calendar_window, shift_months
from app.agent.overview_clarification import WINDOW_MESSAGE, OverviewClarification
from app.agent.overview_policy import (
    focus,
    metric_table,
    mixed_focus,
    presentation,
    strip_focus,
)
from app.agent.overview_positions import (
    BASELINE_CLAUSE,
    add_position_comparisons,
    comparison_intent,
    peer_question,
    requested_group,
)
from app.agent.overview_summary import game_insights, summary_paragraphs
from app.agent.scope_policy import absence_cue_text, has_specific_metric
from app.agent.semantics import (
    PLAYOFF_ROUND_LABELS,
    SemanticError,
    aggregate,
    load_contract,
)
from app.seasons import (
    SEASON_TOKEN_RE,
    SEASONS,
    coverage_bounds,
    extract_seasons,
    season_bounds,
)

METRICS = (
    ("pts", "Points"),
    ("reb", "Rebounds"),
    ("ast", "Assists"),
    ("stl", "Steals"),
    ("blk", "Blocks"),
)

# Participation conditions the full-period overview cannot represent. "Out" counts
# only as a status ("is out", "with B out"), not "out of" or "find out". The word
# "teammates" alone is a relationship, not a condition ("compare teammates A and B").
ABSENCE_CUES = re.compile(
    r"\b(?:without (?:(?:his|her|their|a|the) )?teammates?|inactive|dnp|absen(?:t|ce)"
    r"|sidelined|unavailable|healthy scratch(?:es)?"
    r"|did(?: not|n[’']?t) play|missed(?! (?:shots?|field goals?|free throws?|threes?|3s)\b)"
    r"|sat|sits|sitting)\b"
    r"|(?<!\bfind )(?<!\bfigure )(?<!\bcheck )(?<!\bwork )(?<!\bpoint )(?<!\bturn )(?<!\bturns )"
    r"(?<!\bturned )(?<!\bbreak )(?<!\bstand )(?<!\blook )(?<!\bsort )\bout\b(?!\s*(?:of\b|-))",
    re.I,
)
ABSENCE_MESSAGE = (
    "This overview covers every game in the period and cannot filter by teammate "
    "availability. Ask how one player did when a named teammate was out, or remove "
    "the condition."
)


NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "couple of": 2,
    "couple": 2,
}
# Vague counts use the same default as "recently": the last 10 appearances.
VAGUE_GAME_COUNTS = ("few", "several", "handful of")
MAX_RECENT_APPEARANCES = 82
_COUNT = "|".join(
    sorted((re.escape(word) for word in NUMBER_WORDS), key=len, reverse=True)
)
RECENT_GAMES_RE = re.compile(
    r"\b(?:(?:over|in|across|during|for)\s+)?(?:(?:his|her|their|the)\s+)?"
    r"(?:last|past|previous|latest|most\s+recent|recent)\s+"
    r"(?:(?P<count>\d+|" + _COUNT + "|" + "|".join(VAGUE_GAME_COUNTS) + r")\s+)?"
    r"(?P<unit>games?|appearances?|outings?)\b",
    re.I,
)
TRAILING_WORD_RE = re.compile(
    r"\b(past|last|preceding)\s+(?:(" + _COUNT + r")\s+)?(months?|weeks?|days?)\b",
    re.I,
)


def _count(value: str | None, unit: str) -> int | None:
    if value is None:
        # "last game" means one; a bare "last games" is a vague recent window.
        return 1 if not unit.lower().endswith("s") else 10
    text = re.sub(r"\s+", " ", value.strip().lower())
    if text.isdigit():
        return int(text)
    if text in VAGUE_GAME_COUNTS:
        return 10
    return NUMBER_WORDS.get(text)


def extract_recent_games(question: str) -> tuple[str, int | None]:
    """Find a "last N games" window (digits or words) and remove it.

    The window always ends at the latest recorded appearance up to today, so
    a question without dates still means the most recent games.
    """
    match = RECENT_GAMES_RE.search(question)
    if not match:
        return question, None
    count = _count(match["count"], match["unit"])
    if count is None or not 1 <= count <= MAX_RECENT_APPEARANCES:
        raise SemanticError(
            "clarification_required",
            f"Please choose between 1 and {MAX_RECENT_APPEARANCES} recent games.",
        )
    return question[: match.start()] + question[match.end() :], count


def normalize_trailing_words(question: str) -> str:
    """Rewrite "past two weeks" as "past 2 weeks".

    Bare "last week"/"past month" keep their existing calendar handling.
    """

    def replace_words(match: re.Match) -> str:
        if match[2] is None:
            return match[0]
        count = NUMBER_WORDS[re.sub(r"\s+", " ", match[2].lower())]
        return f"{match[1]} {count} {match[3]}"

    return TRAILING_WORD_RE.sub(replace_words, question)


def wants_overview(question):
    from app.agent.game_filters import extract_game_filters
    from app.agent.game_performance import wants_game_performance
    from app.agent.scoring_report import is_scoring_question

    if wants_game_performance(question):
        return False
    try:
        question = extract_game_filters(question).cleaned_question
    except SemanticError:
        return False  # The semantic scope guard supplies the exact refusal.
    original = peer_question(question.split("\nClarification:", 1)[0])
    if is_scoring_question(original.partition("\nSelected player: ")[0]):
        return False
    return (
        bool(
            re.search(
                r"\b(perform(?:ing|ed|ance)?|overview|stats|statistics|profile|contribut(?:e[ds]?|ing|ions?)|assessment|all[ -](?:around|round)|scoring|shooting|playmaking|rebounding|defen[cs]e|defend(?:ed|ing)?)\b"
                r"|\bhow\b[^?\n]*\b(?:play(?:ed|ing)?|do(?:ing)?|done|fare[ds]?)\b"
                # No statistic named: "How was X", "How good was X", "What kind of
                # season did X have" default to the all-category overview.
                r"|^\s*how\s+(?:good|well|(?:was|is|has)\b(?![^?\n]*\b(?:many|much|often|long|old|tall)\b))"
                r"|\bwhat\s+(?:kind|sort)\s+of\s+(?:a\s+)?(?:season|year)\b"
                r"|\b(?:tell me about|summari[sz]e)\b[^?\n]*\b(?:season|year)\b",
                original,
                re.I,
            )
        )
        and not mixed_focus(original)
        and not has_specific_metric(
            strip_focus(original) if focus(original) != "general" else original
        )
        and not bool(
            re.search(
                r"\b(fantasy|rank|top|compare|versus|vs|opponent|against|home|away|road|who|which|leaders?|led|best|most|highest|percentages?|game[ -]logs?|game[ -]by[ -]game)\b",
                # "most recent N games" is a time window, not a ranking cue.
                re.sub(
                    r"\bmost\s+recent\b",
                    "recent",
                    BASELINE_CLAUSE.sub("", original),
                    flags=re.I,
                ),
                re.I,
            )
        )
    )


REPORT_BASELINE = re.compile(r"\busing (season|prior-year) baseline\b", re.I)


def overview_scope(
    question, selected_season, today=None, *, comparison=None, playoff_round=None
):
    from app.agent.game_filters import extract_game_filters

    extracted = extract_game_filters(question)
    question = extracted.cleaned_question
    comparison = comparison if comparison is not None else comparison_intent(question)
    # Report controls deliberately use a narrow, replayable clause. Resolve
    # season boundaries here, before source selection and coverage checks.
    baseline = REPORT_BASELINE.search(question)
    if baseline:
        if (
            comparison.get("baseline_period")
            or playoff_round
            or REPORT_BASELINE.search(question, baseline.end())
        ):
            raise OverviewClarification("window_baseline", WINDOW_MESSAGE)
        question = question[: baseline.start()] + question[baseline.end() :]
    question = peer_question(question)
    question = question.replace("–", "-")
    if ABSENCE_CUES.search(absence_cue_text(question)):
        # Never return a full-period overview with the absence filter dropped.
        raise SemanticError("clarification_required", ABSENCE_MESSAGE)
    first = bool(re.search(r"\bfirst (?:two|2) appearances\b", question, re.I))
    if re.search(r"\bfirst \w+ (?:appearances|games)\b", question, re.I) and not first:
        raise SemanticError(
            "clarification_required",
            "Please use an explicit date range or first two appearances for this overview.",
        )
    if first:
        question = re.sub(r"\bfirst (?:two|2) appearances\b", "", question, flags=re.I)
        if not playoff_round and not re.search(
            r"playoffs?|regular season", question, re.I
        ):
            question += " regular season"
    from app.agent.scope_policy import (
        requested_playoff_round,
        round_scope_message,
        subgame_scope_message,
    )

    if message := round_scope_message(question, round_coverage=bool(playoff_round)):
        raise SemanticError("unsupported_scope", message)
    if message := subgame_scope_message(question):
        raise SemanticError("unsupported_coverage", message)
    if not re.search(MONTH_PATTERN, question, re.I):
        question = re.sub(
            r"\b((?:19|20)\d{2})\s+(playoffs?|postseason)\b",
            lambda m: f"{int(m[1]) - 1}-{m[1][-2:]} {m[2]}",
            question,
            flags=re.I,
        )
    today = today or semantic_today()
    from app.agent.time_defaults import resolve_time_defaults

    question, _, _ = resolve_time_defaults(question, today)
    question, recent_count = extract_recent_games(question)
    recent = recent_count is not None
    question = normalize_trailing_words(question)
    explicit = re.search(
        r"\bfrom (\d{4}-\d{2}-\d{2}) (?:to|through) (\d{4}-\d{2}-\d{2})\b",
        question,
        re.I,
    )
    trailing = re.search(
        r"\b(?:past|last|preceding)\s+(\d+)\s+(months?|weeks?|days?)\b", question, re.I
    )
    end = today
    as_of = re.search(r"\bas[ -]of\s+(\d{4}-\d{2}-\d{2})\b", question, re.I)
    if as_of:
        try:
            end = date.fromisoformat(as_of[1])
        except ValueError as exc:
            raise SemanticError(
                "clarification_required", "Please provide a valid as-of date."
            ) from exc
    calendar_scope = calendar_window(question, end)
    if comparison.get("baseline_period") and (
        first or recent or explicit or trailing or calendar_scope or as_of
    ):
        raise OverviewClarification("window_baseline", WINDOW_MESSAGE)
    if calendar_scope and (explicit or trailing):
        raise SemanticError(
            "clarification_required",
            "Please specify a single calendar window or date range.",
        )
    if trailing and SEASON_TOKEN_RE.search(question):
        raise SemanticError(
            "clarification_required",
            "Please use explicit start and end dates when combining a trailing window with a named season.",
        )
    baseline_playoff_round = comparison.get("baseline_playoff_round")
    phase_text = BASELINE_CLAUSE.sub("", question)
    season_text = phase_text if playoff_round else question
    if explicit:
        try:
            start, end = (date.fromisoformat(d) for d in explicit.groups())
        except ValueError as exc:
            raise SemanticError(
                "clarification_required", "Please provide valid start and end dates."
            ) from exc
    elif calendar_scope:
        start, end, calendar_month = calendar_scope
    elif trailing:
        n, unit = int(trailing[1]), trailing[2].lower()
        if not 1 <= n <= 1095:
            raise SemanticError(
                "clarification_required",
                "Please choose a positive window within the available three seasons.",
            )
        start = (
            shift_months(end, n) + timedelta(days=1)
            if unit.startswith("month")
            else end - timedelta(days=n * (7 if unit.startswith("week") else 1) - 1)
        )
    else:
        if re.search(r"\b(last|past|prior|previous|since|yesterday)\b", question, re.I):
            raise SemanticError(
                "clarification_required",
                "Please specify a date range (from YYYY-MM-DD through YYYY-MM-DD) or a number of days, weeks, or months.",
            )
        try:
            named = extract_seasons(season_text)
        except ValueError as exc:
            raise SemanticError("unsupported_coverage", str(exc)) from exc
        if len(set(named)) > 1:
            raise SemanticError(
                "clarification_required",
                "For a combined overview, please specify the start and end dates.",
            )
        season = (
            named[0]
            if named
            else comparison.get("baseline_season")
            if playoff_round
            and comparison.get("baseline_season")
            and not re.search(r"\b(?:19|20)\d{2}\b", phase_text)
            else selected_season
        )
        if recent and as_of and not named:
            candidates = [
                s
                for s in SEASONS
                if season_bounds(s)[0] <= date.fromisoformat(as_of[1])
            ]
            if not candidates:
                raise SemanticError(
                    "unsupported_coverage",
                    "The as-of date precedes available archives.",
                )
            season = candidates[0]
        start, end = season_bounds(season)
        if (
            recent
            and as_of
            and not named
            and date.fromisoformat(as_of[1]).year == int(season[:4])
            and date.fromisoformat(as_of[1]).month >= 7
        ):
            # A recent-game request may need the preceding season during the
            # off-season/start of season; retain its explicit upper date/phase.
            previous = SEASONS[min(SEASONS.index(season) + 1, len(SEASONS) - 1)]
            start = season_bounds(previous)[0]
        end = min(end, today, date.fromisoformat(as_of[1]) if as_of else today)
    try:
        named_seasons = extract_seasons(season_text)
    except ValueError as exc:
        raise SemanticError("unsupported_coverage", str(exc)) from exc
    if calendar_scope and any(
        start < season_bounds(season)[0] or end > season_bounds(season)[1]
        for season in named_seasons
    ):
        raise SemanticError(
            "clarification_required",
            "The calendar window conflicts with the named season. Please specify one date range.",
        )
    if end < start or end > today or (as_of and end > date.fromisoformat(as_of[1])):
        raise SemanticError(
            "clarification_required",
            "Please choose an ordered date range ending no later than today.",
        )
    previous_end = start - timedelta(days=1)
    previous_start = (
        shift_months(previous_end, int(trailing[1])) + timedelta(days=1)
        if trailing and trailing[2].lower().startswith("month")
        else start - (end - start + timedelta(days=1))
    )
    phases = ["Regular Season", "Playoffs"]
    if re.search(r"\b(?:excluding|except|without)\b", question, re.I):
        raise SemanticError(
            "clarification_required",
            "Please state the included phase: regular season, playoffs, or both.",
        )
    phase_text = BASELINE_CLAUSE.sub("", question)
    if re.search(r"\b(regular[ -]season|playoffs?|postseason)\b", phase_text, re.I):
        regular = bool(re.search(r"regular[ -]season", phase_text, re.I))
        playoffs = bool(re.search(r"playoffs?|postseason", phase_text, re.I))
        phases = (["Regular Season"] if regular else []) + (
            ["Playoffs"] if playoffs else []
        )
    if re.search(
        r"\b(?:(?:preseason|play-in|playin|play in tournament|summer league)\b|(?:quarter|injur)\w*)",
        question,
        re.I,
    ):
        raise SemanticError(
            "unsupported_coverage",
            "This overview covers regular-season and playoff box scores only.",
        )
    if calendar_scope and calendar_month:
        previous_start = shift_months(start, 1)
        previous_end = start - timedelta(days=1)
    elif calendar_scope and re.search(r"\bpast month\b", question, re.I):
        previous_start = shift_months(previous_end, 1) + timedelta(days=1)
    if baseline_playoff_round:
        playoff_round = requested_playoff_round(phase_text)
    if playoff_round:
        phases = ["Playoffs"]
    previous_phases = list(phases)
    if not trailing and not explicit and not calendar_scope:
        if phases == ["Playoffs"]:
            # A full playoff overview compares against this season's regular season.
            previous_start, previous_end = start, end
            previous_phases = ["Regular Season"]
        else:
            previous_start = shift_months(start, 12)
            previous_end = shift_months(end, 12)
    if recent:
        # Actual last-N/prior-N bounds are resolved from this bounded pool later.
        previous_start, previous_end = start, end
        previous_phases = list(phases)
    if comparison.get("baseline_period"):
        if comparison.get("baseline_season"):
            b_start, b_end = season_bounds(comparison["baseline_season"])
            previous_start, previous_end = b_start, min(b_end, today)
        else:
            previous_start, previous_end = (
                (shift_months(start, 12), shift_months(end, 12))
                if comparison["baseline_period"] == "prior_season"
                else (start, end)
            )
        previous_phases = comparison.get("baseline_phases") or list(phases)
    if baseline:
        anchor = next(
            (s for s in SEASONS if season_bounds(s)[0] <= end <= season_bounds(s)[1]),
            None,
        )
        if not anchor or start < season_bounds(anchor)[0] or first:
            raise SemanticError(
                "unsupported_scope",
                "Choose a period within a single season for this baseline.",
            )
        prior_year = baseline[1].lower() == "prior-year"
        if prior_year and anchor == SEASONS[-1]:
            raise SemanticError(
                "unsupported_coverage",
                "The prior season is outside available coverage.",
            )
        reference = SEASONS[SEASONS.index(anchor) + int(prior_year)]
        previous_start, previous_end = season_bounds(reference)
        previous_end = min(previous_end, today)
        previous_phases = list(phases)
        comparison = {
            **comparison,
            "baseline_period": "prior_season" if prior_year else "same_season",
            "baseline_season": reference,
            "baseline_phases": previous_phases,
        }
    comparison_label = (
        f"{PLAYOFF_ROUND_LABELS[baseline_playoff_round]} from {previous_start} through {previous_end}"
        if baseline_playoff_round
        else f"{' + '.join(previous_phases)} from {previous_start} through {previous_end}"
    )
    seasons = [
        s
        for s in SEASONS
        if season_bounds(s)[0] <= max(end, previous_end)
        and season_bounds(s)[1] >= min(start, previous_start)
    ]
    if not seasons or start < season_bounds(SEASONS[-1])[0]:
        raise SemanticError(
            "unsupported_coverage",
            "The requested period starts before available 2023–24 coverage.",
        )
    return dict(
        **extracted.query_fields,
        **({"playoff_round": playoff_round} if playoff_round else {}),
        **(
            {"baseline_playoff_round": baseline_playoff_round}
            if baseline_playoff_round
            else {}
        ),
        comparison_intent=comparison,
        **({"report_baseline": baseline[1].lower()} if baseline else {}),
        recent_appearances=recent_count,
        first_appearances=2 if first else None,
        start=start,
        end=end,
        explicit_start=bool(explicit or trailing or calendar_scope),
        explicit_end=bool(explicit or trailing or calendar_scope or as_of),
        previous_start=previous_start,
        previous_end=previous_end,
        phases=phases,
        previous_phases=previous_phases,
        comparison_label=comparison_label,
        seasons=seasons,
        chart_grain="daily" if (end - start).days < 31 else "monthly",
    )


def identity_profile(player, rows):
    appearances = sorted(
        (r for r in rows if r["player_id"] == player["player_id"]),
        key=lambda r: str(r["game_date"]),
    )
    return {
        "player": {
            "player_id": player["player_id"],
            "player_name": player["player_name"],
            "team_abbr": appearances[-1].get("team_abbr") if appearances else None,
            "games_sampled": len(appearances),
            "headshot_url": f"https://cdn.nba.com/headshots/nba/latest/1040x760/{player['player_id']}.png",
        },
        "profile_url": f"/players/{player['player_id']}",
    }


def scoped_identity_profile(player, rows, scope):
    """Describe the answer's identity and scope, without current ranking data.

    Callers supply only the appearances used by the answer. Frozen studies that
    do not publish those rows omit team and appearance counts rather than looking
    them up from a different season.
    """
    profile = identity_profile(player, rows)
    phase = scope.get("phase", "Regular Season")
    phase = "regular season and playoffs" if phase == "Both" else phase.lower()
    profile["scopeLabel"] = (
        f"{scope['season']} {phase} · "
        f"{scope.get('start') or 'season start'} through "
        f"{scope.get('end') or 'latest source date'}"
    )
    return profile


def resolve_overview_player(question, players, rows, selected=None):
    """Resolve only observed names/aliases; never choose between colliding IDs."""
    original, _, reply = question.partition("\nClarification:")
    original = original.split("\nSelected player:", 1)[0]

    def mentioned(text):
        from app.agent.name_matching import _spans
        from app.agent.player_suggestions import resolve_player_name

        spans = _spans(text, players)
        hits = []
        for p in players:
            for name in (p["player_name"], *p.get("aliases", [])):
                for match in re.finditer(
                    r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.I
                ):
                    # A short alias cannot discard a misspelled or unknown
                    # surname. Let the full-name policy handle that span.
                    if any(
                        a <= match.start()
                        and b >= match.end()
                        and b - a > match.end() - match.start()
                        for a, b in spans
                    ):
                        continue
                    for candidate in resolve_player_name(name, players)["matches"]:
                        hits.append((match.start(), match.end(), candidate))
        return list(
            {
                p["player_id"]: p
                for start, end, p in hits
                if not any(
                    a <= start and b >= end and b - a > end - start for a, b, _ in hits
                )
            }.values()
        )

    candidates = mentioned(original)
    if selected:
        from app.agent.player_suggestions import _rank_matches

        # Validate against the full credible pool, not the five-option display
        # limit, so an explicit full-name selection can reach a later match.
        _, ranked = _rank_matches(original, players)
        allowed = candidates or [p for _, p, _, _ in ranked]
        return [p for p in allowed if p["player_id"] == selected.get("player_id")]
    if reply and candidates:
        direct = mentioned(reply)
        candidate_ids = {p["player_id"] for p in candidates}
        direct = [p for p in direct if p["player_id"] in candidate_ids]
        if len(direct) == 1:
            return direct
        by_team_or_id = []
        for p in candidates:
            team = identity_profile(p, rows)["player"]["team_abbr"]
            if re.search(r"\b" + str(p["player_id"]) + r"\b", reply) or (
                team and re.search(r"\b" + re.escape(team) + r"\b", reply, re.I)
            ):
                by_team_or_id.append(p)
        if len(by_team_or_id) == 1:
            return by_team_or_id
    return candidates or mentioned(reply)


def recent_comparison(rows, start, end, contract):
    """Compare two covered weeks inside the primary period, never the full average."""
    current_start = end - timedelta(days=6)
    previous_start = current_start - timedelta(days=7)
    previous_end = current_start - timedelta(days=1)
    if previous_start < start:
        return None
    latest = [row for row in rows if str(row["game_date"]) >= str(current_start)]
    prior = [
        row
        for row in rows
        if str(previous_start) <= str(row["game_date"]) <= str(previous_end)
    ]
    if min(len(latest), len(prior)) < 2:
        return None
    metrics = []
    for key, _ in METRICS:
        metric = contract.metric(key)
        now, before = (
            aggregate(sample, metric, "average") for sample in (latest, prior)
        )
        metrics.append(
            {
                "key": key,
                **now,
                "previous": before,
                "change": (
                    now["value"] - before["value"]
                    if now["value"] is not None
                    and before["value"] is not None
                    and not now["missing_component_games"]
                    and not before["missing_component_games"]
                    else None
                ),
                "unit": "per game",
                "change_unit": "per game",
            }
        )
    return {
        "label": "Recent change",
        "start": str(current_start),
        "end": str(end),
        "previous_start": str(previous_start),
        "previous_end": str(previous_end),
        "observed_games": len(latest),
        "previous_appearances": len(prior),
        "metrics": metrics + context_metrics(latest, prior),
    }


def _report_trends(extra, buckets, grain, contract):
    """Add report-only series without changing the chart planner's candidates."""
    for item in extra:
        key = item["key"]
        if key not in ("min", "ts_pct") or item["missing_component_games"]:
            continue
        metric = contract.metric(key)
        points = []
        for bucket, rows in sorted(buckets.items()):
            summary = aggregate(
                rows, metric, "ratio" if metric.denominator else "average"
            )
            if summary["value"] is None:
                # A zero shooting denominator isn't 0% or a continuous trend.
                break
            points.append(
                {
                    "x": bucket,
                    "y": summary["value"] * (100 if metric.unit == "ratio" else 1),
                    "meta": f"{bucket} · {len(rows)} games",
                }
            )
        else:
            if points:
                item["trend"] = {"grain": grain, "points": points}


@timed("overview")
def build_overview(
    question, evidence, players, scope, selected=None, *, interactive=True
):
    evidence.validate()
    candidates = resolve_overview_player(question, players, evidence.rows, selected)
    from app.agent.name_matching import match_name_question

    name_match = match_name_question(question, players) if not candidates else None
    if name_match and name_match["status"] == "ok":
        candidates = name_match["matches"]
    name_notes = (
        [name_match["notice"]] if name_match and name_match.get("notice") else []
    )
    empty = dict(
        assumptions=[],
        tables=[],
        charts=[],
        metric_definitions=[],
        followups=[],
        player_profile=None,
        tool_calls=[],
        semantic_evidence=None,
    )
    if len(candidates) != 1:
        suggestions = name_match["matches"] if name_match else []
        return {
            **empty,
            "status": name_match["status"] if name_match else "clarification_required",
            "answer": (
                name_match["message"]
                if name_match
                else "More than one player matches that name. Select a player or provide their full name and team."
            ),
            "clarification_options": [
                {
                    "player_id": p["player_id"],
                    "player_name": p["player_name"],
                    "team_abbr": identity_profile(p, evidence.rows)["player"].get(
                        "team_abbr"
                    ),
                    "label": p["player_name"],
                }
                for p in candidates or suggestions
            ],
        }
    player = candidates[0]
    from app.agent.game_filters import filter_description, filter_scope
    from app.agent.semantics import (
        PLAYOFF_ROUND_LABELS,
        Query,
        _apply_game_filters_with_status,
        apply_game_filters,
    )

    predicates = filter_scope(scope)
    playoff_round = scope.get("playoff_round")
    filter_query = Query(
        "pts",
        scope["seasons"][0],
        "average",
        season_type="Playoffs" if playoff_round else "Both",
        player_id=player["player_id"] if playoff_round else None,
        playoff_round=playoff_round,
        **predicates,
    )
    filter_query.validate(load_contract().metric("pts"))
    if scope.get("recent_appearances") or scope.get("first_appearances"):
        scope = dict(scope)
        scope["previous_phases"] = list(scope["phases"])
        games = sorted(
            (
                r
                for r in apply_game_filters(
                    [
                        r
                        for r in evidence.rows
                        if r["season_type"] in scope["phases"]
                        and scope["start"]
                        <= date.fromisoformat(str(r["game_date"]))
                        <= scope["end"]
                    ],
                    filter_query,
                )
                if r["player_id"] == player["player_id"]
                and r["season_type"] in scope["phases"]
                and scope["start"]
                <= date.fromisoformat(str(r["game_date"]))
                <= scope["end"]
            ),
            key=lambda r: (str(r["game_date"]), r["game_id"]),
        )
        if games:
            n = scope.get("first_appearances") or scope["recent_appearances"]
            chosen, baseline = (
                (games[:n], [])
                if scope.get("first_appearances")
                else (games[-n:], games[-2 * n : -n])
            )
            scope["start"] = date.fromisoformat(str(chosen[0]["game_date"]))
            scope["end"] = date.fromisoformat(str(chosen[-1]["game_date"]))
            if not scope.get("report_baseline"):
                scope["previous_end"] = scope["start"] - timedelta(days=1)
                scope["previous_start"] = (
                    date.fromisoformat(str(baseline[0]["game_date"]))
                    if baseline
                    else scope["previous_end"]
                )
                scope["comparison_label"] = (
                    "Prior recorded appearances in the same season and phases"
                )
            scope["chart_grain"] = "daily"
    start, end = scope["start"], scope["end"]

    def rows_between(lo, hi, phases, query=filter_query):
        return _apply_game_filters_with_status(
            [
                r
                for r in evidence.rows
                if r["season_type"] in phases
                and lo <= date.fromisoformat(str(r["game_date"])) <= hi
            ],
            query,
        )

    current, current_cohort_complete = rows_between(start, end, scope["phases"])
    previous_phases = scope.get("previous_phases", scope["phases"])
    comparison_spec = scope.get("comparison_intent") or {}
    optional_baseline = not (
        comparison_spec.get("baseline_period") or comparison_spec.get("baseline_phases")
    )
    baseline_playoff_round = scope.get("baseline_playoff_round")
    previous_query = (
        replace(
            filter_query,
            season_type="Playoffs",
            player_id=player["player_id"],
            playoff_round=baseline_playoff_round,
        )
        if baseline_playoff_round
        else replace(filter_query, playoff_round=None)
        if previous_phases == ["Regular Season"]
        or (playoff_round and comparison_spec.get("baseline_phases") == ["Playoffs"])
        else filter_query
    )
    baseline_round_unavailable = False
    try:
        previous, _ = rows_between(
            scope["previous_start"],
            scope["previous_end"],
            previous_phases,
            previous_query,
        )
    except SemanticError as exc:
        if exc.code != "unsupported_scope" or not optional_baseline:
            raise
        previous = []
        baseline_round_unavailable = True
    own = [r for r in current if r["player_id"] == player["player_id"]]
    prior = [r for r in previous if r["player_id"] == player["player_id"]]
    contract = load_contract()
    recent = (
        recent_comparison(own, start, end, contract)
        if scope.get("allow_recent_comparison")
        else None
    )
    baseline_covered = (
        not baseline_round_unavailable
        and scope.get("baseline_coverage_available", True)
        and scope["previous_start"] >= season_bounds(SEASONS[-1])[0]
    )
    for season in scope["seasons"]:
        for phase in scope["phases"]:
            bounds = coverage_bounds(season, phase)
            if (
                bounds[0] <= end
                and bounds[1] >= start
                and (season, phase) not in evidence.covered_scopes
            ):
                raise SemanticError(
                    "unsupported_coverage", f"Missing {season} {phase} source coverage."
                )
        for phase in previous_phases:
            bounds = coverage_bounds(season, phase)
            if (
                bounds[0] <= scope["previous_end"]
                and bounds[1] >= scope["previous_start"]
                and (season, phase) not in evidence.covered_scopes
            ):
                baseline_covered = False
    grain = scope.get("chart_grain", "daily" if (end - start).days < 31 else "monthly")
    metrics, charts = [], []
    grouped = defaultdict(list)
    for row in current:
        grouped[row["player_id"]].append(row)
    buckets = defaultdict(list)
    for row in own:
        bucket = str(row["game_date"])
        buckets[bucket if grain == "daily" else bucket[:7]].append(row)
    for key, label in METRICS:
        metric = contract.metric(key)
        value = aggregate(own, metric, "average")
        baseline = aggregate(prior, metric, "average")
        delta = (
            value["value"] - baseline["value"]
            if baseline_covered
            and value["value"] is not None
            and baseline["value"] is not None
            and not value["missing_component_games"]
            and not baseline["missing_component_games"]
            else None
        )
        points = []
        for bucket, rows in sorted(buckets.items()):
            stats = aggregate(rows, metric, "average")
            if stats["value"] is not None:
                points.append(
                    {
                        "x": bucket,
                        "y": stats["value"],
                        "meta": f"{bucket} · {stats['valid_games']} / {len(rows)} games with {label.lower()} data",
                    }
                )
        # Do not draw a continuous trend across missing metric observations.
        if points and not value["missing_component_games"]:
            charts.append(
                {
                    "type": "line",
                    "title": f"{key.upper()} — {'game-by-game' if grain == 'daily' else 'monthly average'}",
                    "grain": grain,
                    "x_label": "Game date"
                    if grain == "daily"
                    else "Month with appearances",
                    "y_label": label + " per game",
                    "series": [{"key": key, "label": label, "points": points}],
                }
            )
        metrics.append(
            {
                "key": key,
                "label": label,
                **value,
                "previous": baseline,
                "change": delta,
                "trend": {"grain": grain, "points": points},
                **({"monthly": points} if grain == "monthly" else {}),
            }
        )
    phase = (
        PLAYOFF_ROUND_LABELS[playoff_round]
        if playoff_round
        else " + ".join(scope["phases"])
    )
    extra = context_metrics(own, prior, baseline_covered=baseline_covered)
    if interactive:
        _report_trends(extra, buckets, grain, contract)
    from app.agent.overview_percentiles import add_percentiles

    overview_cohort_complete = evidence.cohort_complete and current_cohort_complete
    cohort = grouped if overview_cohort_complete else {}
    add_percentiles(metrics + extra, cohort, player["player_id"], contract.min_games)
    add_position_comparisons(
        metrics + extra,
        cohort,
        player["player_id"],
        scope,
        evidence.position_context,
        question,
    )
    insights = game_insights(own)
    display_policy = presentation(
        metrics + extra, question, len(own), contract.min_games, insights=insights
    )
    scope = {
        **scope,
        "previous_appearances": len(prior),
        "comparison_intent": scope.get(
            "comparison_intent", comparison_intent(question)
        ),
        **(
            {"baseline_coverage_available": False} if baseline_round_unavailable else {}
        ),
    }
    paragraphs = summary_paragraphs(
        player["player_name"],
        metrics + extra,
        scope,
        len(own),
        insights,
        display_policy["profile"],
    )
    from app.agent.overview_insights import VERSION, select_insights

    selected_insights = (
        select_insights(
            metrics + extra,
            scope,
            phase.replace("Regular Season", "regular-season")
            .replace("Playoffs", "playoff")
            .replace(" + ", " and "),
            display_policy["profile"],
        )
        if own
        else []
    )
    if selected_insights:
        display_policy["takeaways"] = [
            dict(
                insight_id=f["id"],
                area=f["area"],
                title=f["title"],
                text=f["summary"],
                role="context",
                icon="shield" if f["area"] == "Defensive activity" else "chart-bar",
            )
            for f in selected_insights
        ]
    if len(selected_insights) == 1 and selected_insights[0].get("game_variation"):
        v = selected_insights[0]["game_variation"]
        if (
            scope["comparison_intent"]["requested_group"]
            and not scope["comparison_intent"]["baseline_requested"]
            and not selected_insights[0]["peer_keys"]
        ):
            # Keep the direct unavailable answer in prose; useful game evidence
            # belongs in the sidebar instead of repeating the missing cohort.
            display_policy["takeaways"] = []
        display_policy["takeaways"].append(
            dict(
                insight_id=selected_insights[0]["id"],
                area="Variation",
                title="Game-to-game spread",
                text=v["spread_text"],
                role="context",
                icon="chart-bar",
            )
        )
        if v["peak_text"]:
            display_policy["takeaways"].append(
                dict(
                    insight_id=selected_insights[0]["id"],
                    area="Standout",
                    title="Highest recorded game",
                    text=v["peak_text"],
                    role="context",
                    icon="chart-bar",
                )
            )
    from app.agent.overview_variation import FOCUS_METRICS

    focus_key = FOCUS_METRICS[display_policy["profile"]]
    focal_metric = next(m for m in metrics + extra if m["key"] == focus_key)
    peer = focal_metric.get("peer_comparison", {})
    requested = requested_group(question)
    from app.agent.overview_insights import missing_focus

    missing_requested = missing_focus(metrics + extra, display_policy["profile"])
    fulfilled = not missing_requested and (
        not requested
        or (peer.get("kind") == "position" and peer.get("mode") != "withheld")
    )
    fulfillment = {
        "status": "complete" if fulfilled else "partial",
        "requested_group": requested,
        "metric_key": focus_key,
        "reason": None
        if fulfilled
        else "incomplete_requested_metric"
        if missing_requested
        else peer.get("fallback_reason") or "ineligible_comparison",
    }
    if 0 < len(own) < contract.min_games:
        display_policy["takeaways"] = []
    answer = "\n\n".join(paragraphs)
    return {
        **empty,
        "status": "ok" if own else "no_observations",
        "answer": "\n\n".join(name_notes + [answer]),
        "scope_assumptions": name_notes,
        "name_resolutions": [name_match["resolution"]] if name_notes else [],
        "clarification_options": [],
        "player_profile": identity_profile(player, own),
        "tables": [
            metric_table(
                metrics + extra, display_policy["primary_keys"], "Key metrics"
            ),
            metric_table(
                metrics + extra,
                [
                    m["key"]
                    for m in metrics + extra
                    if m["key"] not in display_policy["primary_keys"]
                ],
                "Additional metrics",
            ),
        ],
        "charts": charts,
        "assumptions": [
            f"Requested dates: {start} through {end}; {phase}. All matching available seasons are combined.",
            f"Comparison: {scope.get('comparison_label', str(scope['previous_start']) + ' through ' + str(scope['previous_end']))}."
            + (
                (
                    " The optional comparison is unavailable because playoff rounds could not be isolated for that baseline."
                    if baseline_round_unavailable
                    else " The full-period baseline is outside the verified publication."
                    if scope.get("baseline_coverage_available") is False
                    else " Baseline extends outside available archives; changes are unavailable."
                )
                if not baseline_covered
                else ""
            ),
            (
                f"Percentiles compare qualified players in the same dates and phases, with at least {contract.min_games} appearances and complete components. Shooting ranks require 100 FGA for FG%/TS%/eFG%, 50 FTA for FT%, or 50 3PA for 3P%. TOV ranks favor fewer turnovers; MIN describes exposure. Ties share the percentage of other qualified players strictly worse. These provisional project rules are not NBA official qualification."
                if overview_cohort_complete
                else "League ranks and percentiles are unavailable for this source."
                if not evidence.cohort_complete
                else "League ranks and percentiles are withheld because playoff-round coverage is incomplete across peers."
            ),
            f"Source: {evidence.source}; data through {max(evidence.data_through.values())}. No games or missing values are fabricated.",
            "Charts show "
            + (
                "game-by-game values on recorded game dates"
                if grain == "daily"
                else "monthly per-game averages for months with appearances"
            )
            + "; gaps without appearances are omitted.",
            "Shooting percentages use aggregate makes and attempts; percentage changes are percentage points. TS% uses the 0.44 free-throw approximation. Per-36 rates are descriptive, not causal effects.",
            *([filter_description(scope)] if predicates else []),
            *(
                [
                    f"Recent change compares {recent['start']} through {recent['end']} "
                    f"({recent['observed_games']} appearances) with {recent['previous_start']} "
                    f"through {recent['previous_end']} ({recent['previous_appearances']} appearances)."
                ]
                if recent
                else []
            ),
        ],
        "metric_definitions": [
            {
                "key": m[0],
                "label": m[1],
                "definition": "Sum of recorded "
                + m[1].lower()
                + " divided by games with a recorded value",
                "unit": "per game",
            }
            for m in METRICS
        ]
        + [{k: m[k] for k in ("key", "label", "definition", "unit")} for m in extra],
        "semantic_evidence": {
            "presentation": display_policy,
            "insight_version": VERSION,
            "insights": selected_insights,
            "request_fulfillment": fulfillment,
            "snapshot_id": evidence.snapshot_id,
            "summary_paragraphs": paragraphs,
            "summary_context": paragraphs[-1] if len(paragraphs) > 1 else "",
            "game_insights": insights,
            "scope": {
                k: str(v) if isinstance(v, date) else v for k, v in scope.items()
            },
            "metrics": metrics + extra,
            **({"recent_comparison": recent} if recent else {}),
            "game_ids": [r["game_id"] for r in own],
            "report_games": [
                {
                    "date": str(row["game_date"]),
                    "opponent": row.get("opponent_abbr"),
                    **{
                        key: row.get(key)
                        for key in ("pts", "reb", "ast", "stl", "blk", "min")
                    },
                }
                for row in sorted(
                    own if interactive else [],
                    key=lambda r: (str(r["game_date"]), r["game_id"]),
                )
            ],
            "player_id": player["player_id"],
            "source": evidence.source,
            "data_through": str(max(evidence.data_through.values())),
            "min_games": contract.min_games,
            "cohort_complete": overview_cohort_complete,
        },
    }
