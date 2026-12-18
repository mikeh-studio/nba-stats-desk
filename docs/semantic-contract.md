# Governed metric semantics

The executable definition is
[`app/agent/semantic_contract.yml`](../app/agent/semantic_contract.yml), version
`nba_semantics/0.1`. The calculation engine validates scope and source evidence
before producing typed results. This guide describes the supported contract;
metric discoverability alone does not imply every question or operation is supported.

## Identity, scope, and evidence

- Player appearances have unique `(season, game_id, player_id)` keys. Game IDs
  remain strings. Names resolve against observed identities; ambiguity requires
  clarification instead of choosing a player.
  All Ask spelling matches use identities from the route's source roster only.
  Clear minor full-name typos may resolve under `player_name_match/1`, with the
  name used disclosed in the answer. Partial names and competing identities
  require clarification; no credible match returns unavailable without statistics.
- Historical team filters use the team on the appearance, not a current profile.
  Season and regular-season/playoff scope remain explicit in results.
- Governed metric queries default to Regular Season. The bounded correction of
  a provably descriptive study-kind plan applies `ResearchQuery`'s Regular Season
  default instead of the inherited study Both default. Correctly classified
  model-authored breakdown phases remain unchanged, including Both.
  Broad player overviews
  have a distinct scope: unqualified phase includes both regular season and
  playoffs; explicit trailing calendar windows end today and can combine supported
  archives. Answers disclose their dates and phases.
- The optional `playoff_round` filter requires Playoffs scope and selects one
  of `first_round`, `conference_semifinals`, `conference_finals`, or
  `nba_finals`. Ask uses explicit round evidence or canonical 10-digit NBA
  playoff game IDs. Ask withholds round statistics when the selected season
  lacks round evidence or any in-scope playoff appearance has an unresolved
  round. A year naming a round identifies the season ending in that year.
  Verified nonparticipation can still answer the request. Gold game and
  player-game models expose round and series fields only for canonical playoff
  games. The round number and name use the same resolved round.
- `dim_player_season_position` has one row per season and player with a listed
  position, `position_groups/2` membership, and source provenance. The current
  player-reference feed supplies dated profile observations, so the model
  marks them unverified and emits no historical profile copies. Ask peer
  comparisons require verified season roster or dated team-document evidence
  in the active snapshot or bundle, along with 95% classification coverage.
  Season-position records require a checksummed context with explicit season
  approval and a source reference, SHA-256, date, and locator on each record.
- Appearance windows use recorded appearances; calendar windows preserve their
  dates even when there are no observations. Missing appearances are not zero
  production, and a small sample is not automatically missing source data.
- Corrected historical statistics do not reconstruct what the warehouse knew
  at an earlier instant. Source-through, report, and ingestion times are distinct.

## Aggregation and units

Calculate at full precision and round only for display. Return observed games,
valid games, missing-component counts, and ratio components where applicable.

| Metric family | Rule |
| --- | --- |
| Counting statistics | Sum components for totals; divide by valid recorded appearances for per-game averages |
| Games played (`gp`) | Count recorded appearances at unique season/game/player grain; total only, independent of missing box-score components |
| Minutes | Minutes for totals; minutes per game for averages |
| FG%, 3P%, FT% | Ratio of summed makes to summed attempts |
| eFG% | `(SUM(FGM) + 0.5 * SUM(3PM)) / SUM(FGA)` |
| TS% | `SUM(PTS) / (2 * (SUM(FGA) + 0.44 * SUM(FTA)))` |
| Points/assists per 36 | `36 * SUM(stat) / SUM(minutes)` |
| Fantasy and attributed-points proxies | Explicit versioned formulas in the executable contract; not official league-provider scores |

The engine retains shooting ratios internally. Publication Ask uses the engine's
percentage-scaled `display_value` with a `%` suffix; a raw `value` fallback retains
the ratio label. Unavailable ratios remain unavailable. Overview context displays
them on a 0–100 scale, with changes in percentage points. Per-36 rates remain distinct
from per-game averages. A zero denominator is unavailable, not zero percent.
For example, games shooting 1/1 and 0/9 combine to 10%, not 50%.

Null components remain unknown. Partial individual averages disclose their valid
sample; incomplete inputs suppress comparison changes and ranking eligibility.
No missing game, quarter score, or injury status is fabricated.

Two-player comparisons retain the same definitions for shooting efficiency,
turnovers and points/assists per 36 minutes. Additional comparison sections bind
both sides to the scorecard's dates and phases, retain metric components and
valid/observed appearances, and withhold differences for partial inputs or zero
denominators. Percentage differences are percentage points. Lower turnover
averages are described as lower rather than an overall playmaking advantage.

## Qualification and supported answers

Per-game averages use 65% of each team's games in the selected range, rounded
up, for Ask rank and percentile eligibility. Team schedules use the selected
dates and game filters before player stat predicates are applied. Missing team
identity yields incomplete evidence. Explicit minimums take precedence.
For players changing teams, the first recorded appearance with the new team
starts the next stint. Facts and aggregate serving share the calculation.
A model plan that compares two seasons' leaderboards for a one-period question
without comparison wording keeps the selected season only when it is the sole
requested season. Explicit multiple seasons are preserved for validation, including
when joined by “and”; unsupported comparisons return no statistics.
Shooting rankings require an explicit attempt
threshold or clarification. Ties share rank; player IDs give stable display order.
Percentiles disclose their eligible cohort; singleton cohorts are unavailable.
Turnover direction distinguishes ball security from a request for most turnovers.

Governed Ask supports metric summaries, rankings, percentiles, comparisons,
and individual metric game logs. Broad overviews and two-player scorecards have
separate presentation contracts described in [Ask workspace](ask-workspace.md).
Unsupported scopes require clarification or an unsupported result. Similarity
and legacy analytical tool paths must not be mistaken for universal governed
semantic coverage. The planner cannot submit arbitrary SQL.

## Source and evaluation boundaries

Warehouse capture uses fixed bounded queries, snapshot identity and completeness
validation. Frozen snapshot completeness establishes retrieval of its warehouse
rows, not independent completeness of NBA source observations. Historical injury
ordering cannot be claimed from ambiguous game times; see the explicit cutoff
in [Player context](pages.md#player-context).

`BigQuerySemanticSource.capture(seasons)` keeps the ordinary all-phase capture
contract. Call `capture_scoped(seasons, phases)` for explicit canonical phases, or
wrap the source in `ScopedSemanticSource` for the warehouse loader protocol. Each
UNION branch constrains season and phase with typed parameters before retrieval.
Coverage records only observed scopes; a regular-season snapshot cannot certify
playoff coverage. Cache identity includes source mode, relation configuration,
phase scope and trusted policy, as well as seasons. Retrieval timestamp, count
checks, checksum, null validation and truncation rejection still apply.

The Cloud Run publication composition supplies the standard conversational Ask
engine with the verified player facts from the authorized current release.
Broad current-season summaries use the release's dates and phase. Explicit
dated requests retain their scope and return an unavailable result when the
release cannot cover it. Historical-only requests continue to use the ordinary
archive. A current and historical comparison requires separate source lineage
for each side and is unavailable through the single-release reader.

Each publication-backed answer identifies the release and its coverage in
`publication_id` and `source_coverage`. The conversation retains that release
for subsequent analysis, including a player's selection after a clarification.
A saved retry revalidates any earlier identity choices against that publication
and asks for any choice the saved prompt could not recover. Ask validates the
retained release against active authority before returning facts. A withdrawn, expired, or inaccessible release withholds the answer. An
overview can summarize recorded games even when the publication
lacks independent cohort completeness. League ranks and percentiles require a
manifest-bound coverage certificate. The dedicated verified three-point
leaderboard retains its separate qualification and release contract.

For exact-game analysis, `game_performance/1` keeps the resolved player, game,
publication, box-score metrics and pregame sample together. Each baseline uses
the same player, season and phase before the selected game. Changes are
computed at full precision and withheld for incomplete metrics. Optional
both-team context verifies played participant membership and point totals
against the published final score. Team shares sum player-credited counts.
The offensive rebound rate is player-credited offensive rebounds divided by
those rebounds plus the opponent's player-credited defensive rebounds. A
missing roster, unreconciled rebound split or zero denominator withholds that
comparison. Rebound component averages require reconciliation in every
appearance in the pregame sample.

Trusted server composition may install an immutable `SourcePolicy` before app
lifespan with `configure_source_policy`, or propagate it through
`source_policy_scope`. It binds season/relation pairs, canonical phases, snapshot
timestamp, explicit identity IDs, source mode, row/byte caps and timeouts. No
request payload configures it. It applies without Ask request tracing, including
to startup and health reads. Conflicting process, context and repository policies
fail closed. A restricted repository denies ordinary SQL and legacy identity
fallbacks; only complete generated capture and fixed ID-bounded identity query
shapes with matching typed parameters may dispatch. This comparison is not a
general SQL parser or an arbitrary-SQL rewrite. Destination jobs, scripts, unknown
job options and reads above the configured byte cap are rejected. Optional
position-context artifacts are not approved by this source policy and fail closed.

The explicit `retained_local_review` mode constructs `RetainedReviewSource`
directly from approved relation bindings. It never probes an archive or falls
back to ESPN, another season, or the serving cache. Its validated snapshot/output
carries the retained relations, a local-review note and
`archive_status: unavailable`; selecting this mode asserts the operator-reviewed
archive limitation and does not repair archive publication. Ordinary archive and
optional ESPN routing remain separate. Source policy alone does not enable a
local-only HTTP ingress requirement; application composition must enforce that
boundary when exposing a retained review session.

Identity lookup reuses an already loaded complete scoped snapshot when available;
otherwise it sends one fixed query to the approved relation, season, phases and
IDs with the same snapshot timestamp and limits. A plain overview may add a
prior period as optional context. Under a source policy, unapproved seasons used
only by that optional context are omitted before retrieval when a complete, simple
scoped-overview form is recognized. Additional or ambiguous modifiers retain the
prior dependency and fail closed when it is unauthorized. Explicit year-over-year
comparisons cannot become optional context. The requested dates,
phases and required seasons remain unchanged. Previous-period metadata is retained
so missing evidence withholds changes and baseline insights. Explicit baseline
requests remain subject to source authorization. Conflicting names and truncated
results fail without fallback. Duplicate names with distinct IDs remain ambiguous.
Name-resolution rosters contain only approved identity IDs; statistical cohort
rows remain complete. A single approved identity season is independent of the UI
shell's default season. For multiple approved seasons, callers must choose an
approved season explicitly or through the repository's selected season. Synthetic
IDs exercise these contracts; real identities and source access require separate
source verification.

Public synthetic fixtures exercise identity, dates, ratios, missingness, ranking,
and evidence boundaries. Historical evaluations compare against frozen reference
results. Run instructions are in [Evaluation](evaluation.md). Passing fixtures
establishes tested behavior, not universal model accuracy or production deployment.

See [Players and research breakdowns](pages.md#players-and-research-breakdowns) for shared detailed queries, multi-stat teammate studies, and versioned pregame context.

Dynamic availability comparisons preserve focal/exposure roles and attach the
executed request and per-group game IDs to every metric. A teammate predicate
cannot be represented by the ordinary `Query` contract and must never be reduced
to an unfiltered summary. See [dynamic teammate availability](ask-workspace.md#dynamic-teammate-availability)
for source membership, absence, missingness, rate and attribution rules.

Availability policy `availability/2` uses final positive minutes as participation
truth. Sample qualification is separate: the default 50% prior-ten median filter
excludes limited appearances from comparisons, not games-played totals. Five
prior appearances are required; no baseline uses the current or future game.
Both participating players are checked, and every scoped record is reconciled
once. Zero-minute verified membership and final DNP evidence can establish
non-participation; null/missing minutes cannot. See the Ask guide for adjustable
thresholds, inclusion overrides, source verification, and policy versioning.

Explicit phase requests require source coverage for every requested phase.
Default availability comparisons may use the available phase only when the
answer and chart label it and disclose missing phases; follow-up scope carries
the covered phases. Classification provenance identifies either the supporting
statistics snapshot/game/player key or the actual final-box-score/Out-report
source. Injury bulletins are not evidence for statistics-based classifications.

Player split evidence uses `player_splits/1`. The ordinary `Query` accepts
historical `team_abbr`/`opponent_abbr`, `home_away=HOME|AWAY`,
`game_result=W|L`, and `weekdays` as distinct Monday-zero through Sunday-six
integers. `stat_filters` contains raw-component predicates with exactly
`component`, `op` (`gt`, `gte`, `lt`, `lte`, `eq`) and a finite numeric `value`.
Predicates combine with AND, and run before last-N or prior-N appearance selection.
A valid filter with no matches returns no observations. Missing or unknown source
membership for any requested predicate withholds the result even if another
predicate would exclude that row. Named scalar and game-log queries check the
focal player's relevant dated appearances; ranking, percentile and league-reference
queries require membership across their relevant cohort. Unfiltered missing metric
components retain ordinary partial/unavailable semantics.

`select_query_rows(evidence, query)` exposes the shared validated selection before
any presentation cap, including independently selected per-player appearance
windows. It retains cohort rows for ranking membership; individual derived series
select the focal player after this step. `apply_game_filters` shares the predicate
logic with already scoped overview/scorecard evidence. `Both` does not erase a phase-versus-
phase comparison. Explicit split groups execute independently under the same
metric contract. Incomplete components suppress differences even when a partial
individual average can be displayed. Percentage changes remain percentage points.

Warehouse home/away follows official schedule designation when available. A
neutral-site game can have a designated home side; this field does not establish
home-court advantage or physical venue. Repaired schedule assignments retain
source hashes and a change ledger.

Award lookup is separate reference evidence, not a metric calculation. The
versioned award catalog supplies aliases, scope, season, NBA player ID and source
provenance through one shared resolver. Winner-only answers require no warehouse
coverage. Performance composition verifies identity and preserves award season;
missing statistics never change the winner. MVP variants are distinct awards;
unknown awards and unsupported conditions must not become player clarifications.
Finals-only performance is withheld until round scope is connected. Tests in
`tests/test_award_lookup.py` cover every catalog award and season, aliases,
lookup-only and composed answers, follow-up scope, stale context, provenance,
unsupported variants and JSON/SSE parity.

Broad player performance questions (including “how did he perform/play/do” and
“how has he been doing”) use the full overview when no specific metric or
unsupported condition is requested. The generic metric planner cannot silently
replace basketball performance with a fantasy proxy. Fantasy queries require
explicit intent or a metric-preserving continuation of an existing fantasy
analysis; otherwise Ask requests clarification before executing the query.

Overview prose is deterministic and shared between the API answer and the UI
through `semantic_evidence.summary_paragraphs`. Broad responses lead with findings;
`summary_context` identifies a final scope paragraph (including baseline game
count and distinct peer qualifications) for compact UI rendering without changing
the canonical answer. Summary comparisons use the
already-validated metric changes, never differences between rounded display
values. Partial metrics cannot support headline, efficiency, or minutes claims.
Percentages and per-36 rates are not appended to a per-game sentence; the full
values and their units remain available in the detailed evidence and tables.

Overview comparison scope includes `previous_phases`, alongside explicit date
bounds and a display label. Full playoffs use same-season regular-season
appearances as the baseline; source coverage is checked independently for both
phases. `semantic_evidence.game_insights` records the scoring distribution and
peak game identity used in focused scoring prose. Broad prose selects supported relationships across scoring opportunity, efficiency,
creation and non-scoring activity. It does not require every value in the prose.
`semantic_evidence.insights` records selected claim IDs and supporting metric keys.
Peer prose requires versioned qualification and matching cohort distribution data. Summary and
takeaways share comparison eligibility and the display-change threshold; raw
changes cannot bypass an explicitly suppressed `display_change`. No new metric
or composite impact calculation is introduced. Distribution claims require complete
scoring coverage. Round-specific requests fail closed before querying evidence;
season-wide observations cannot stand in for a requested Finals or playoff round.

### Opponent splits

The `opponent_splits` Ask route groups a single resolved player's recorded
appearances by opponent. It defaults to the selected regular season and also
supports Playoffs, a verified playoff round, an inclusive date range within one
season, the last N recorded appearances, and a home or away filter. Venue and
phase filters apply before selecting the last N appearances. The route uses
governed game-grain evidence from the selected warehouse, bundle or pinned
publication. Metric-only follow-ups retain that player and scope.
Specify an NBA season as `YYYY-YY` or give explicit dates for a calendar
period. A standalone year in a season request needs clarification when its
meaning is ambiguous.
Use a numeric game count for recent windows, such as `last 3 games`. The
answer discloses when fewer verified appearances are available in the
requested scope.
Single-opponent filters, within-game periods, and league-average comparisons
require separate requests when combined with opponent splits.

The `opponent_splits/1` evidence includes each opponent's appearance count and
verified team W–L record, with unknown outcomes counted separately. The default
view shows PTS, TS%, FG%, 3P%, AST, REB and plus-minus. Counting stats expose
totals and per-game averages. Explicit metric requests require a complete
match to supported metrics. A qualifier such as “in the paint” requires
its own connected statistic. Shooting ratios retain their summed inputs,
numerator, denominator and valid-game counts. For example, TS% uses summed
points divided by `2 × (sum(FGA) + 0.44 × sum(FTA))`. FG%, 3P% and FT% pool makes
and attempts, and eFG% pools `FGM + 0.5 × 3PM` over FGA. Games missing a required
input are omitted for that metric. A zero denominator yields an unavailable
rate. Changes use the player's entire in-scope sample as the baseline, including
the opponent's games. Count-stat changes are per-game differences and shooting
changes are in percentage points.

The struggle score is the equal-weight mean of the standardized deficits in
PTS per game, pooled TS%, and plus-minus per game. For each metric, subtract the
opponent's value from the in-scope baseline and divide by the population standard
deviation of valid individual-game values. The score omits metrics with no
usable baseline or zero spread. An opponent needs a value for every remaining
metric to receive a score. Higher scores indicate tougher observed matchups.
Scores sort descending, then by more appearances and opponent abbreviation for
ties. The answer identifies the toughest and best observed matchups only
when the extreme scores differ beyond the numerical tie tolerance of
`math.isclose` with an absolute tolerance of `1e-9`. Opponents with fewer than three
games are flagged as small samples. Plus-minus captures team scoring margin
during the player's minutes, so the score is descriptive. The toughest-opponent
game log retains dates, game IDs, outcomes and the requested metrics for review.

The prose, matchup stats, baseline changes and game log have claim bindings to
the scoped evidence. Enforcement requires every destination defined by that
evidence, including every opponent row. The frontend validates table cells
against canonical evidence and lets the reader expand the baseline changes
and source game log.

## League reference and similarity contracts

`league_baseline/2` compares a governed individual summary with pooled player
appearances in the explicitly disclosed shared calendar scope. It includes the
focal player, uses a one-appearance minimum, aggregates the complete cohort without
top-N truncation, and withholds differences if either sample has incomplete
components. Last-N calendar bounds are the first and last selected player appearance.
Version 2 replaces the full peer membership and repeated league game IDs with a
count and deterministic membership digest, avoiding season-sized browser payloads. See [Ask workspace](ask-workspace.md#governed-similarity-and-league-references)
for supported language and weighting. Dashboard baseline values are not reused.

`league_baseline/3` adds two independently selected, explicitly bounded operands.
For example, “Compare Avery Example assists during the full 2024-25 regular season
against the league average over the last 2 games” retains the player's season
average and a distinct league appearance window. The inverse uses “Avery Example
assists over the last 2 games against the league average during the full 2024-25
regular season”; either operand order is accepted. Each operand binds its own
season, phase and period through a separate validated `Query`. An unqualified
appearance operand inherits the opposite operand's stated season and phase.
Explicit ISO date operands must each fit one supported archive with declared
source coverage. Their literal dates determine required archives before loading
the source roster, overriding an unrelated selected season. Appearance windows
are bounded to 1–100 recorded appearances. Equal player/league N values still
retain independent membership: each league player's latest N appearances can
fall outside the focal player's latest-N calendar interval.

The independent league last-N definition is **up to N matching recorded
appearances per player**, followed by pooling across all contributing players,
including the focal player. Predicates apply before each player's appearance
selection. Players with at least one matching appearance remain included when
fewer than N are recorded; actual per-player counts/date bounds, the number of
short windows and a partial-window warning remain in evidence. Missing appearances
are never invented. Count averages weight appearances equally; shooting ratios
pool complete components. Missing components remain unknown, disclose valid and
observed samples, and suppress the difference/chart; zero denominators remain
unavailable. Source completeness and cohort coverage are required before either
period executes. The two aggregates do not establish a trend or significance.

The compatible player/baseline envelope carries `independent_periods: true`,
separate player and baseline scopes/provenance, actual source-through cutoffs,
and the peer-membership count/SHA-256 digest. Answer text, table period cells and
chart metadata disclose the two periods. Neither a requested full season nor a
source cutoff establishes games beyond the returned snapshot. A global leading
season clause retains the shared-calendar `/2` convention. A bare league-side
“in 2024-25” also retains shared scope; “full”, “entire”, or original “recent
season” wording requests its independent full-season meaning. The effective
numeric season remains pinned through identity selection and follow-up; original
recent wording is used only to retain operand ownership. Unknown modifiers,
asymmetric filters and unrecognized operand grammar remain refused.

`similarity_reference/1` validates a separate published feature-profile result;
it is not an ordinary metric query. The profile must match the selected identity
and season. Self/duplicate neighbors and missing, nonfinite or out-of-range scores
invalidate the answer. No model-authored similarity numbers or filter substitutes
are accepted. Publication hashes identify returned evidence, not an independently
verified training run or model build version.

### Recent statistical similarity and verified nonparticipation

`recent_statistical_similarity/1` compares complete last-N appearances using
PTS/REB/AST by default, equal standardized metric distances, explicit cohort
membership and per-player date bounds. It is separate from published season
profiles and does not imply playing-style similarity. Its returned score is not
interchangeable with the season-profile score.

`event_participation/1` carries curated participation records with their original
reason and source. `event_participation/2` can verify nonparticipation from a
complete season cohort that covers the regular season and playoffs, with source,
snapshot, and round-game IDs. Every observed round game needs an independent
participant manifest that agrees with its player rows for both teams. Each
expected series needs consecutive game numbers in date order and must end with
the winner's fourth win. A source without a round's manifests leaves absence
unverified.
The player needs a regular-season or earlier-playoff
appearance, and neither the player nor any recorded season team can have appeared
in the round. Curated records take precedence for matching requests. Verified
nonparticipation yields `not_applicable` with empty tables and charts. The gold
`fct_player_event_participation` model also records observed participants at
`(season, event_name, player_id)` grain. An absent record leaves participation
unknown. See [Ask workspace](ask-workspace.md#governed-similarity-and-league-references).

Player identities use accent and punctuation folding within the active source
cohort. A surname or suffix-free full name becomes an alias only when it
identifies one player across the cohort's observed name spellings. Generated
single-token aliases require at least two letters and exclude Ask scope and
metric words. Curated nicknames also require an
unambiguous observed identity. Shared names retain identity clarification.

Availability questions accept “how many points … average”; award lookups accept
“Name the MVP winner” and “Who received MVP”. These wording variants preserve
the same bounded scope checks; unsupported additional constraints still refuse.

Overview presentation retains full aggregates but withholds displayed changes
when either comparison sample has fewer than five valid appearances or partial
components. Ratio sample notes disclose pooled attempts; the games floor does
not establish shooting ranking eligibility or statistical precision. See
[Ask overview sample policy](pages.md#ask-overview-metrics-and-samples).


The planner contract `semantic_intent/3` makes aggregation provenance server-owned.
The planner's `aggregation_source` is bounded advisory metadata; missing or
incorrect labels cannot authorize or veto execution. The server derives
`aggregation_resolution` from current explicit intent, compatible previous summary
scope, the approved omitted default, or an existing metric/operation convention.
Concrete values that contradict explicit or inherited aggregation still fail.
Planner-only fields are stripped before constructing `Query`. Noneligible
model-selected semantics remain identified as `planner_selected`; this is not a
new default for other metrics. GP, game logs and ratios retain their constraints.

An explicitly named player's single dated PTS summary with omitted aggregation
uses **points per game**. Canonical identity, metric aliases and calendar/date
scope determine eligibility independently of proposed query fields. One shared
literal interval resolver accepts ISO date-to/through-date and
between-date-and-date forms, regardless of introductory from/over/during words.
Recognized unresolved or competing date anchors require clarification; reversed
or invalid literal intervals refuse with `invalid_scope`, rather than executing
an invented total. Existing calendar resolution is reused. Contradictory
identity, metric, operation, dates, season, phase or extra filters fail before
literal scope replacement. Explicit total/average cues cannot be erased by model
provenance. A partial follow-up retains a compatible previous aggregation;
a complete named metric/time request (including a season) may start fresh.
Supported explicit totals and averages retain their ordinary filters. Recognized
negated aggregation/phase phrases require affirmative clarification; they never
establish the opposite intent. Percentage and GP conventions
are not replaced by an incompatible inherited count aggregation. A prior GP or
game-log total is an operation convention, not transferable user aggregation
intent. Per-game count charts retain game-log total values; percentage rankings
retain ratios when a threshold describes total attempts. “Total rebounds per
game” names the combined rebound statistic at a per-game rate.

The existing open-ended “since [month year]” path is outside the closed-interval
default. Its per-game plan must match the independently resolved month start;
model-selected totals or unspecified aggregation clarify. Existing source-anchor
and model-proposed end-date handling remain in effect: this legacy path does not
independently establish the upper bound. It reports `legacy_average_compatibility`
resolution, not an unconstrained planner choice. Additional date anchors or
numeric windows cannot use this path to bypass interval checks. Ambiguous terse
clarification replies cannot execute an uncued guessed total; a complete named
dated request or explicit aggregation reply can resolve that ambiguity. Existing resolved rolling windows likewise retain
their separate semantics without acquiring the dated-PTS default.

Recognized “how many points” requests clarify total versus per-game unless the
aggregation is affirmative. Omitted dated PTS with a recognized opponent filter
also clarifies, including when a planner drops that filter. Explicit supported
totals/averages retain their filters. Road and away games share the canonical
AWAY scope. Mixed regular-season/playoff language requires affirmative combined
intent rather than silently selecting Playoffs.

Predictions, causal calculations and unsupported additional game filters are
withheld. These literal guards are not a complete
natural-language parser: arbitrary unfamiliar wording still depends on model
interpretation. There is no whole-question word whitelist or universal language
accuracy claim.

The unchanged arithmetic divides valid points by valid recorded appearances:
zero is valid, missing points remain unknown, and valid/observed counts are
visible. Defaulted answers disclose the choice through assumptions and
`query_plan.aggregation_policy` (`dated_points_per_game_v3`), including the actual
model `original_aggregation`, chosen average, unit and validated scope. A validated
omitted request resolves total, average or unspecified model proposals to average;
a ratio proposal remains invalid for PTS. Diagnostic model labels remain separate
from authoritative `aggregation_resolution` provenance.
Explicit averages receive no default disclosure.

Broad overview windows up to 31 inclusive days use game-date chart buckets; longer
windows use monthly averages. Grain is explicit in scope, charts and metric trend
evidence. Named month/year and dated week scopes resolve deterministically; a
partial or conflicting calendar phrase requires clarification. A month without a
year uses the documented conversational default, disclosed in the answer. Calendar-month
comparisons use the preceding full calendar month. Table abbreviations and change
colors do not alter canonical metric values, sample rules or full-name evidence.
See [Ask overview presentation](pages.md#performance-over-time).

Overview presentation has a separate, versioned percentile qualification policy:
five complete appearances, at least two qualified players including the focal player,
and provisional attempt floors of 100 FGA for FG%/TS%/eFG%, 50 FTA for FT%, and
50 3PA for 3P%. TOV ranks lower values favorably; MIN ranks exposure. The general
overview shows eleven metrics with FG%/FT%/TS% last. Direct governed ranking
queries retain their explicit attempt-threshold contract. See
[overview policy](pages.md#samples-and-comparisons).


## Metric distributions

Overview ranked metrics carry `ask_metric_distribution/1` evidence. Among players
uses exactly the same qualified cohort as the percentile, with pooled percentages
or per-game averages. Peer histogram counts must sum to cohort size. A finite
unqualified focal value is shown as a dashed marker outside the cohort, without
assigning a percentile. Median, quartiles and extrema use linear interpolation at
`(n - 1) * p`; quartiles describe observed spread, not confidence intervals.

Across games uses individual valid recorded appearances in the same scope.
Missing components and zero denominators are omitted and counted separately;
recorded zero-event counts remain observations. Shooting game medians are distinct
from pooled period percentages; per-game attempts accompany the observations.
TS% observations expose both FGA and FTA. A compact game selector supports touch
and keyboard inspection alongside the chart dots.
Dots are bounded to the latest 300 valid appearances, with truncation disclosed;
summary statistics and histograms always retain all valid observations. Integer
count distributions retain discrete bins when the range has at most 41 values;
otherwise histograms use 12 equal-width bins. Membership follows the emitted
left-inclusive boundaries; the final bin includes its maximum.
Constant samples use one bin and empty distributions remain empty.

The percentile cell opens a native modal metric drawer without expanding table
rows. It is a 440px side panel on desktop and a bottom sheet capped at 78dvh/640px
on phones. The initial view is Among players; Across games is a second toggle.
Escape/close return focus to the originating metric. The TS% calculation tooltip
remains separate. Saved responses without distribution evidence retain their
existing controls and values; the browser never reconstructs distributions.


## Calendar metric archive binding

A fresh resolved metric date range binds all overlapping supported seasons to
`Query.seasons`, with the same explicit dates in the evidence and renderer.
Required archives are loaded before calculation; an unavailable archive cannot
be replaced by a partial-period value. Explicit named seasons constrain dates,
and inherited season ordering/identity remain intact. Resolved rolling-year
phrases use request/as-of anchored dates; existing source-anchored numeric-month
queries keep their established window rules. Month comparisons retain separate
validated per-query periods and load their required archive union. Source loads
remain bounded to the supported archive allowlist.

### Position Overview references

Overview position references are additive under `ask_position_peers/3`; existing
league percentile fields retain their arithmetic and distribution. Membership
requires independently reviewed historical listed positions, metric-specific
eligibility and explicit cohort scope. See [position policy](overview-insights.md#position-comparisons-and-focused-profiles-v3)
for mapping, provenance, coverage, ordinal/percentile gates and private tracking.


### Overview variation and requested-peer fulfillment

See [question-first comparisons and variation](overview-insights.md#question-first-comparisons-and-variation-v4)
and [request fidelity](overview-insights.md#request-fidelity-and-review-regressions)
for the shared contract. An unavailable explicitly requested cohort is partial,
never an answered league substitute. Game spread and dated highs use the requested
metric and full scoped sample; all displayed comparisons retain their reference.


Frozen v1 teammate-study answers preserve imported original-sample, complete-case
raw and adjusted assists estimates as distinct claims. All differences are reported
Out with no appearance minus participated, in assists per game. Nominal cluster
intervals and p-values remain diagnostics, never validated significance or causal
evidence. `teammate_study_claims/1` binds displayed imported values to their frozen
source paths and scope; it does not recompute the offline model. Metric units and
methodology are v1 exporter invariants. `contrast_basis` distinguishes an explicit
validated source declaration from the assumed v1 contrast when omitted. See the
[serving contract and remaining compatibility boundary](ask-workspace.md#factual-output-reachability).

## Presentation provenance

[Exact presentation bindings](ask-claim-bindings.md) preserve raw aggregate values
and declare scale/rounding separately. A recorded zero is a valid observation;
null is missing, and games played remains independent of metric completeness.
Two played games with 0 and 10 points average 5; a null and 10 points average 10
over one valid game out of two observed games. Zero field-goal attempts do not
imply zero points. Pooled zero attempts produce unavailable shooting efficiency.

The opt-in [local ESPN review adapter](data-sources.md#local-espn-ask-review) supplies mapped,
accepted dev box-score evidence with explicit partial coverage. It disables
league cohort claims and preserves provider-specific game keys.

## Agent serving preparation

See the [Ask serving contract](ask-serving-contract.md) for source-certified
publications, the metric inventory, opt-in Phase 2 routing, request telemetry,
and parity checks. Routing and deterministic planning remain off by default.
Activation requires the contract's fresh measurements and explicit rollout gates;
local and fixture validation do not establish production readiness.


### Optional box-score components and serving compatibility

OREB, DREB and PF are counting metrics supporting totals, per-game averages,
individual game logs, rankings and percentiles under the ordinary missingness and
qualification rules. Their raw components are optional: retained snapshots without
these fields still validate and serve existing metrics; missing new components
remain unavailable and never become zero.

Fixed bounded warehouse capture projects optional OREB/DREB/PF and the warehouse
`wl` outcome through literal JSON paths, so older relation schemas do not fail
merely because those columns are absent. Unknown outcomes remain unknown. Trusted
source policy still authorizes only the exact generated SQL and typed parameters,
with the existing relation, snapshot, row and byte limits.

Serving aggregate capabilities do not represent the new game predicates. Filtered
requests require bound source-certified game detail or the ordinary facts path.
The additive metric inventory retains exact publication contract-digest checks;
existing certified publications require rebuilding against this catalog before
serving with it. No publication, activation or data-source authority is implied.

### Dated and derived metric series

`derived_series/1` supports a single player's single-metric dated appearance trend,
rolling averages over 1–100 selected appearances, and cumulative counting-stat
totals. It reuses the validated row selector and ordinary aggregation engine.
Filters run before trailing-window selection; every selected observation enters
the calculation before the latest 100 points are selected for display.

The first N−1 rolling observations are warmup points without a value. Missing
components remain observations in each window and retain valid/observed/missing
counts; they never become zero. Ratios pool complete components and remain
unavailable at zero denominators. Partial cumulative totals disclose the known
components; charts are withheld if a displayed non-warmup point is partial or
missing. Trend output requires at least two observations and presents raw dated
values without a fitted trend or significance claim. Aggregate evidence retains
game IDs, numerator, denominator and components plus snapshot/source-through scope.
This bounded route accepts validated single-archive ISO date intervals; unsupported
cross-archive series or unrecognized calculation grammar refuse before execution.
Metric-only follow-ups replace the metric inside the retained, validated series
plan and recompute for its current player, mode, rolling N, filters and resolved
source-date cutoff. Count/ratio changes retain their metric conventions; genuinely
incompatible changes, such as a cumulative percentage or a per-game cumulative
total, require clarification. Recovered browser hints without the complete
structured series plan require restatement rather than becoming a scalar answer.

## Querying and adding pooled rates

Use the searchable dictionary at `GET /api/analytics/metrics?q=ast%2Fto`. Listed
operations describe formula support. A typed POST to `/api/analytics/query`
checks actual coverage and returns a side per scope. Add an optional baseline
with the same shape. A partial or absent side suppresses the raw difference.
Explicit windows require both first and last dates. The archive lower bound is
the first game in the selected season and phase across all teams. The sealed
selector must cover that full phase. Before sealing, verify that no earlier
appearances were dropped. Requests starting earlier are withheld. To select
all covered games, omit both API dates or pass two SQL NULLs. The player
explorer offers totals and averages where the definition permits both. The active season requires
an explicit date window inside a verified player publication and a final authority check. The historical API uses the app's research loader. Each result with evidence
names its source in `authority.source` (normally `gold_warehouse`, or
`research_snapshot` or `retained_local_review` when configured). The active
season reports `player_publication` and its publication ID. The API's legacy
`release_id` is the evidence snapshot ID, also in `authority.snapshot_id`.
With rich historical serving enabled, each API request goes through the
serving reader to check the current reference and approval expiry. The API
cache cannot extend a publication's lifetime. Plain warehouse results can
be up to two `AGENT_CACHE_TTL_SECONDS` intervals old across the capture and
API caches. A changed source policy starts a new entry. Snapshot keys include
device, inode, size, modification time and change time. A file change during
loading prevents caching that result. Prefer atomic file replacement.
Cache hits skip capture or file decoding. Query validation still runs.
The endpoint applies `ASK_FORMULA_CACHE_ENABLED` like Ask does.

Only the SQL function follows `nba_analytics.release_status`. Its release ID
belongs to the sealed archive. Revoking that release disables SQL results
independently of the app. API rows report `uses_archive_release_status: false`
inside `authority`. Coverage and values can differ. Use the SQL function for
sealed-release requirements and withdraw app evidence separately. Compare
values across surfaces only after matching their inputs and coverage.

```json
{"metric":"ast_to","scope":{"player_id":201939,"season":"2025-26","phase":"Regular Season"}}
```

Ask “What was Stephen Curry's assists per turnover in the 2025-26 regular
season?” Add a summary and comparison rate by copying the ast_to definition
in semantic_contract.yml. Use a unique alias, approved components and one
independent arithmetic test. The ratio pools appearances that contain both
inputs, including zero turnovers. A zero pooled denominator is unavailable.
The ratio unit displays percent. Plain rates use scale one. Run
`python -m app.agent.analytics_sql` and `pytest tests/test_analytics.py`.
The generated function is deployment SQL. Existing materialized publication
profiles stay frozen. The new rates compute from authorized appearances only.

Follow the [archive rehearsal](archive-analytics.md) for the required expiry,
independent game inventory, isolated installation and benchmark. For archive
setup, stage immutable snapshots under nba_archive with one
player_game_YYYY_YY table per named season and team_game, each carrying
release_id and season_type. Preserve minute precision or mark it unknown.
Verify grain, complete phase coverage, score reconciliation and source rights
before sealing. Build the analytics views in isolation using
`--vars '{"enable_archive_analytics": true}'`, test, then install
contracts/player_metric.sql. Allow analyst access only to approved views
and routines after testing an account without base table privileges.
Keep the selector private. Switch only a single verified release per scope,
disable on revocation, and roll back only to an authorized snapshot.
The current season is excluded from these views.

```sql
select * from nba_analytics.player_metric('ast_to','ratio',201939,'2025-26',
  'Regular Season',NULL,NULL)
```

## Opt-in archive shot events

Both readers require the complete set of phase game IDs and dates, with
exactly one inventory record per game. Missing, duplicate, extra or misdated
records withhold the release even outside a player's last ten appearances.
Shot totals and reconciliation checks apply to the games used for the answer.

An operator may pin an independently verified, immutable historical JSON file
matching `app.agent.shots.Archive` with NBA_SHOT_ARCHIVE_PATH,
NBA_SHOT_ARCHIVE_SHA256 and a timezone-aware NBA_SHOT_ARCHIVE_UNTIL.
Leave them unset unless the exact digest has distribution approval. Restrict
write access to the operator. Remove the pin or file to withdraw access.
Use immutable regular files on a local filesystem with reliable change metadata.
Each server process admits one shot query at a time across Ask and the API.
A concurrent request gets `shot_archive_busy` and can retry. The reader keeps
one verified parse keyed by path, approval digest, device, inode, size and
nanosecond modification and change times. It checks this identity and approval
expiry again before returning. Each query validates current appearance evidence.
Only identical membership values can reuse the last computed digest.
The release must cover the season and phase through the matching appearance
snapshot cutoff. Never infer corner location from season aggregates.
Regulation clocks use remaining milliseconds within a period. Overtime periods
allow at most five minutes. Two-point shots use zone two. Threes must have
verified left_corner, right_corner or above_break classification.

Use the ordinary analytics API with metric corner_three_last10 and a single
undated scope, or ask “Alex Example corner three percentage in the last 10
appearances in the 2024-25 regular season”. The query selects appearances
before joining attempts. An incomplete window, unknown shooter, missing game,
duplicate event or inconsistent team or box score withholds the result.
A complete window without attempts has no defined percentage.

For approved immutable SQL copies, select a single event release for the
corresponding archive release. Keep raw tables private. Stage the normalized
events, explicit reconciled game inventory and a separately approved selector,
then build the optional views with both enable_archive_analytics and
enable_shot_archive. Run contracts/corner_three_last10.sql with bound parameters.
Leave the views disabled until source rights, parity and revocation are tested.

Bind the complete phase membership before selecting ten. The archive digest
uses compact JSON of lexicographically sorted arrays containing game ID, date,
numeric player ID, team abbreviation, FGA, FGM, 3PA and 3PM. Include every
appearance, even with zero shots. Stage those exact rows in
`nba_archive.shot_membership` with season, season_type, release_id and
event_release. Any inventory difference holds the phase.

### Three-point attempt rate

Search for `3PAr` or ask “What was Stephen Curry's three-point attempt rate
in the 2025-26 regular season?” The typed metric key is
`three_point_attempt_rate`. Pool attempts over appearances with both fields
and divide summed three-point attempts by summed field goal attempts.
For 1 of 2 and 2 of 8 the result is 0.30, displayed as 30.0%. This describes
shot selection. Three-point accuracy instead divides makes by three-point
attempts. Ask supports comparisons of two seasons for one player and two players in a shared season. The comparison table shows the requested pooled rate and coverage. Rankings are withheld.
In two-player comparisons, “season totals” and “in total” without a metric
open the general scorecard. “Total points” and “points in total” lead with
the same count and game coverage. Counts display as whole numbers. Requests
for multiple totals or unsupported metrics require clarification.
When adding another tier, or extending a tier, update the explicit catalog
inventory in tests/test_agent_tools.py and regenerate both SQL and JSON.

See [metric onboarding](metric-onboarding.md) for repeatable definition trials, reference questions and private release review.
