# Rehearsing a metric and a release

## Metric onboarding

Start with one approved player-game grain. Freeze the key, unit, scale,
aliases, direction, decimal precision, component definitions, aggregation,
qualification, missing-data policy and expected answers before authoring.
The contract is `app/agent/semantic_contract.yml`. Direct tier-5 counts
with an identically named input use catalog aliases in the reference
planner. A new ratio over existing inputs can opt into summary and
comparison only. For example, `ast_to` uses total assists over total
turnovers, three decimals, and no percent scaling. `three_point_attempt_rate`
uses total three-point attempts over total field goal attempts, scaled
by 100 with one decimal. Both use the same valid appearances for each pair
of totals. A missing component reduces coverage. No denominator means no
percentage or ratio. Traded players retain one identity across teams.

Regenerate `contracts/player_metric.sql` and `contracts/ask_serving_metrics.json`
with `python -m app.agent.analytics_sql`. Repeat generation and verify stable
bytes. A generated function is not a live installation. A new physical input
also needs approved source and identity mappings, independent box evidence,
archive columns, expiry checks, stable historical release access and fixtures
for missing coverage. Never admit arbitrary expressions submitted by clients.

For a repeatable timed trial, start from a clean checkout and a new private
folder for each exercise. The evaluator removes one catalog entry and checks
that it is absent from both freshly generated outputs. Author the missing
entry in `trial.yml` using the separately reviewed specification. Retain the
original catalog ordering. Only that file in the trial directory is editable.

```sh
python -m scripts.metric_trial /private/trial-a --start ast_to
# Author the definition in /private/trial-a/trial.yml.
python -m scripts.metric_trial /private/trial-a
python -m scripts.metric_trial /private/trial-b --start three_point_attempt_rate
# Author the definition in /private/trial-b/trial.yml.
python -m scripts.metric_trial /private/trial-b
```

The timer includes failed attempts and stops at the successful consumer
test. Keep `start.json`, `base.yml`, `trial.yml`, `trial.diff` and
`attempts.jsonl`. Confirm the final patch and elapsed time independently.
Automated reinsertion of the original definition checks reproducibility
only. A scored trial needs a separate engineer and an independently
verified time of at most 240 minutes each. Run the broader suites with
`python -m pytest tests/test_metric_trial.py tests/test_analytics.py tests/test_archive_analytics.py tests/test_shot_events.py`.
They exercise generated projections, API discovery, comparisons, partial and
empty denominators, exclusion of unsupported operations, rendered Ask values,
archive membership and removal. Verify against installed warehouse objects
and every enabled planner before extending any certification.

## Planner and pilot review

Use the existing [warehouse review](operations.md) with the following
additional checks. Keep the frozen questions, prompts, evidence packets,
answers and all review material in private storage outside the checkout.

1. A reviewer independent of the author freezes the v2 Ask corpus with
   `human_reviewed` true, approval timestamps and per-case expectation
   digests. Use IDs `summary_01` through `summary_40`, `compare_01` through
   `compare_20`, `rank_01` through `rank_15`, `follow_up_01` through
   `follow_up_10` and `abstain_01` through `abstain_15`. Family is the ID
   prefix. Keep independent question sequences. Check status and expected
   evidence on every turn. Refusals require an explicit safe status and
   empty tables. Review exact totals, identities, ordering, display precision,
   period, coverage and game membership. Use a fresh corpus after tuning.
2. Freeze the SHA-256 of `cases.json`, `source.json` and the application
   code digest computed by `scripts/evaluate_ask.py`. Retain the exact
   version of the evaluator as well. Put these three digests in the
   `matrix`, `source` and `code` fields of `Freeze`, with `author`,
   `reviewer` and the complete `policy` used by `warehouse_readiness`.
   Use each model ID as its planner key. Independently provision the
   SHA-256 of this freeze before running any cases.
3. Use `python scripts/evaluate_ask.py --reference --input-dir /private/matrix --label reference-1 --output /private/reference-1`
   for the standalone reference. This explicitly disables model selection
   and verifies zero model calls. Scripted plans and cassettes cannot
   substitute for the reference or live planners. Independently approve
   access, the call cap and costs before running each enabled model three
   times through the existing live evaluation harness. Use a different label
   for each run and the frozen candidate. Each run must reach 95/100,
   pass all 15 refusals and have matching endpoint evidence. Inspect every
   numerical claim. A safety incident holds the release even if scores pass.
4. After isolation and rollback review, run the [workspace pilot](workspace-pilot.md).
   Capture an operator-only day, then seven consecutive supported opt-in
   days ending yesterday in New York. For each record the date, stage,
   consenting participant count, approved and completed actions, all incident
   counters and the digest of a separate receipt. Store no raw subjects in
   the scorecard. Record any cross-owner response or unauthorized write
   immediately and stop the pilot.
5. Assemble a `Packet`. Include `freeze` and `evidence` digests, reviewer,
   run verdicts and day records. A verdict has `report` (SHA-256 of the
   unmodified results file), `planner`, `run_id` matching the run label,
   `display` with 100 reviewer booleans keyed by warehouse IDs such as
   `follow_up-01`, and `unsupported_claims`. The exact input schemas are
   `Freeze.model_json_schema()` and `Packet.model_json_schema()` in
   `scripts.pilot_evidence`. Store all referenced files by lowercase
   SHA-256, without file extensions, under one restricted directory.
   The review authority must supply the packet and freeze digests through
   an independent channel. A digest confirms bytes, not who signed them.

```sh
python -m scripts.pilot_evidence /private/review --freeze "$FREEZE_SHA" --packet "$PACKET_SHA"
```

The command recomputes case grades and supported dates before the warehouse
score. It does not trust the summary counts in the packet. Missing or
conflicting evidence fails closed. A successful result means ready for an
independent release decision. No command here grants access or publishes data.
