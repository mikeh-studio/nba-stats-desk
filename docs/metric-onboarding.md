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
python -m scripts.metric_trial /private/trial-a --start ast_to --author "$AUTHOR_A"
# Author the definition in /private/trial-a/trial.yml.
python -m scripts.metric_trial /private/trial-a --start-sha256 "$PIN_A"
python -m scripts.metric_trial /private/trial-b --start three_point_attempt_rate --author "$AUTHOR_B"
# Author the definition in /private/trial-b/trial.yml.
python -m scripts.metric_trial /private/trial-b --start-sha256 "$PIN_B"
```

Have the reviewer save each printed start digest independently before editing.
Default authorship is `rehearsal` and is ineligible for acceptance.
The timer includes failed attempts and stops at the successful consumer
test. Keep `start.json`, `base.yml`, `trial.yml`, `trial.diff` and
`attempts.jsonl`, the frozen catalog and the final `receipt.json`. Confirm the final patch and elapsed time independently.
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
3. Use `python scripts/evaluate_ask.py --reference --pilot-directory /private/review --pilot-freeze "$FREEZE_SHA" --input-dir /private/matrix --label reference-1 --output /private/reference-1`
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

## Building the restricted review directory

Store exact bytes under their SHA-256 names. Supply the digest of the
freeze independently. The reviewer checks identity, rights and signatures
outside these scripts. All clocks use UTC offsets. Keep raw identities,
questions, source bytes, consent and spending records out of Git.

* In `Freeze.starts` record both pinned starts, the second mapping start
  (`MappingStart`), the canonical box ledger digest and the ordered manifest
  digests. The mapping start binds the second manifest. Preserve the start
  seals from before each exercise when assembling the later freeze.
* Use `application_hash(Path.cwd())`, `evaluator_hash()` and
  `digest(Path("scripts/ask_eval/grading.py"))` from `scripts.evaluate_ask`
  for `code`, `evaluator` and `grader`. Retain the source and matrix. Supply
  `development` as the digest of a document with a `cases` list containing
  previously exposed sequences. The checked-in fixture is also excluded.
  Review paraphrases manually.
* Set exactly one reference planner. Use model IDs as keys of both
  `providers` and `call_caps`. A cap covers one entire run, including
  follow-ups, retries and both transports. Budget for three runs per model.
  Pin the approved cost record under `budget` and `proofs.budget_review`.
  Pass both pilot flags on every invocation. For approved model runs set
  the HTTP request limit high enough for both transports and every turn.
  A preflight failure prevents execution. Every pilot call must match the
  approved provider and model before dispatch. Preserve the numbered
  per-call usage records, including failures. A live run requires a model
  planner and at least one successful call. Recollect older results that
  lack provider attribution. Dollar limits and authority to
  call providers remain separate operator controls.
* Store a digest for every `Evidence.proofs` value. For
  `supported_metric_parity` use a JSON object mapping the two metric keys
  to receipt digests. Include each receipt's referenced files. For
  `authorized_event_season` retain the inactive paired season receipt
  and both replay receipts. For `adapter_replay` use `Adapter` with the
  same pair digest, successful test trace, patch and ordered external wait
  evidence. Keep failed attempts on the original clock. Only independently
  documented non-overlapping waits are excluded. Check current approval
  separately before reusing any event artifact.
* Supply `Packet.operations` as the digest of the reviewed 30-day window.
  Include every on-time day’s consumer review bytes. The evaluation release
  stays fixed. The operator and opt-in `Activity` records bind the freeze
  and name the actual publication for that day. Use one-way pseudonymous
  IDs for consenting participants and unique task IDs for approvals and
  completions. The `workspace_isolation` proof uses `Isolation` with the
  exact checklist in `scripts.pilot_evidence.ISOLATION` and trace digests.
* Generate schemas via `model_json_schema()` on `Freeze`, `Packet`,
  `Activity` and `Isolation` in `scripts.pilot_evidence` and `MappingStart`,
  `Trial` and `Adapter` in `scripts.onboarding_review`. Keep all evidence
  in restricted storage for its approved lifetime. Run the warehouse check
  with the frozen policy and use the pilot check for the final decision.
  Older packets missing these fields require fresh evidence.
