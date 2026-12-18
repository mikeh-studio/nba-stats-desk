# Historical analytics rehearsal

The database interface serves sealed historical releases. Use an isolated US
project and a separate operator identity. Keep the base dataset and the staging
views inaccessible to analysts until validation succeeds. Disable the event pilot.
Production grants, mutable snapshots and current-season publication are outside
this procedure.

## Input contract

- `nba_archive.release_selection` has STRING `season`, `season_type` and
  `release_id`, BOOL `selected`, `approved`, `sealed` and `revoked`, DATE
  `coverage_start` and `data_through`, and TIMESTAMP `corrected_at` and `expires_at`.
  Use the verified seal time for the original revision and a new release ID on
  correction. Set expiry to the earliest effective permission deadline.
  Backfill these fields from evidence before upgrading existing installations.
- Stage exactly one selected, approved regular season release for 2023–24,
  2024–25 and 2025–26. Multiple selections suppress the scope, including a
  second revoked selection. The authority view checks expiry at query time.
  Keep the independently verified input rows immutable and withdraw approval
  before any repair. Never append the default gold alias as another season.
- Provide `nba_archive.release_games` with one row per independently reconciled
  game using the three STRING keys above plus STRING `game_id` (preserve leading
  zeroes) and DATE `game_date`. Derive the inventory from the verified schedule.
  Copying the fact keys into this table would hide simultaneous omissions.
- `nba_archive.player_game_YYYY_YY` and `nba_archive.team_game` must supply the
  explicit fields named by the two fact models. Preserve IDs, minute precision,
  null components, opponent mappings and source timestamps. Reconcile game
  membership, unique players, reciprocal teams and totals before sealing.
  Keep immutable, reviewed per-release inputs even when a selector is withdrawn.

## Rehearse without replacing objects

Use a fresh project ending in `-sandbox` with empty `nba_analytics` and private
`nba_archive`. Set the dbt profile target project explicitly. A different
default dataset alone does not isolate these custom schemas. From the repo root
generate an offline plan using the reviewed profile.

    dbt parse --profiles-dir "$PROFILE" --no-partial-parse --vars '{"enable_archive_analytics":true,"enable_shot_archive":false}'
    python -m scripts.archive_analytics --manifest target/manifest.json --project "$PROJECT" > plan.json

The planner checks dbt node identity, project, view schema, source text and
generated contract files. It renders only the three reviewed model templates and
five checks with explicit project references. It does not run the rest of the
dbt project. Inspect `steps` and pin `sha256` externally. Use a reviewed
per-job byte ceiling. The following command performs staging writes.

    python -m scripts.archive_analytics --manifest target/manifest.json --project "$PROJECT" --install-sandbox "$PLAN_SHA" --job-byte-cap "$CAP"

Run only with the reviewed checkout and a role scoped to the sandbox. The
installer uses CREATE without replacement and stops before routine creation if
a check fails. BigQuery DDL is not atomic across objects. Keep access closed
on failure, inspect job history and retain failure evidence. For rollback,
route back to the previous eligible project, revoke test access, then have
the sandbox owner remove only verified new objects in reverse order
(`player_metric`, player and team facts, `release_status`). Verify cleanup
against inventory. Do not drop archive inputs. Use fresh targets for retries.

## Analyst acceptance and performance

Under the analyst identity, verify access to the authorized views and routine
and denial of direct archive reads, other users' scratch space and writes.
Record permissions and job IDs. Compare the same release, dates, player,
aggregations and coverage through SQL, the analytics API and Ask. Check
unsupported scopes on cold and warm requests.

Use the same sealed input releases in a separately installed baseline project
and the sandbox. Include a selected but unapproved 2025–26 Playoffs fixture
in both, with no other selected Playoffs release for that season. Verify the
underlying fixture privately before the negative test. Benchmark permissions
must not include direct archive reads.

Create an independent `ReviewPolicy` per `scripts/warehouse_readiness.py` and
a private JSON config with `baseline` and `candidate` project IDs, positive
integer `player`, `negative_fixture` evidence reference and `expected` by
case ID. Each expectation contains status, value and release_id. Use
`earlier` and `later` season IDs in the order `later/earlier` for comparisons.
An unknown metric retains its authorized release ID. Missing and unapproved
scopes have null IDs. Unavailable answers have null values. Freeze the workload
before running. The same per-case cap applies independently to both lanes.

    python -m scripts.archive_benchmark policy.json config.json > preview.json
    python -m scripts.archive_benchmark policy.json config.json --run "$WORKLOAD_SHA" --access access.json --log fresh.jsonl > results.json

Before accessing archive data the second invocation runs a separate
`SELECT SESSION_USER()` identity check. It requires the frozen analyst
identity and zero billed bytes. The measured queries can bill up to twice
the sum of the policy byte caps.
It runs 30 alternating pairs for each of 20 workloads. It stops on failed
queries, unexpected results, missing billing data, cache hits or cap exhaustion.
The runner verifies the pinned access window before and after each trial.
The log records analyst, start and end times. The audit requires all trials
in order under the same valid approval. A job that finishes after expiry
stops the run and cannot earn credit. Keep the log even for failed runs. A retry needs a fresh budget review.
Use the analyst and performance fields in the independent readiness bundle
for the p95 and relative cost checks. Passing a rehearsal never opens access.

## Evidence for a supervised benchmark

The full-season check requires one release, 1,230 distinct games, 30 unique
team IDs and abbreviations and 82 games per team in each regular season.
Reconcile the independent inventories first. Matching synthetic fixtures
cannot establish source independence.

Keep all evidence outside the repository. Before freezing the workload add a
`freeze` object to the configuration. Include the analyst's BigQuery job
email in `analyst`, an independent `reviewer`, `approval_reference` and
`max_billed_bytes` covering both lanes. Pin `games_sha256`, `teams_sha256`,
`releases_sha256`, `negative_sha256` and `access_sha256`. Use lowercase hex.
The fixed SQL, policy, identities, expectations and these hashes all affect
the workload digest. Validate external signatures and audit logs separately.

Obtain a private access receipt from the test operator. It must identify the
analyst, reviewer, signature_reference, checked_at and expires_at (offset-aware).
In `projects` key both entries by exact project ID. Each entry repeats the
four fixture hashes and includes `checks` for summary, team_view, metric
(allowed) and direct_archive, other_workspace, write (denied). Each check
requires a distinct reference and result. Denials also require a verified
existing target (`target_verified` true) and reason `accessDenied`. Test writes
only on a disposable canary with separate authorization. A missing object,
login failure or network error cannot demonstrate isolation.

The offline audit uses separate digests for the ordered job log and the
independent consumer and recovery packet.

    python -m scripts.archive_benchmark policy.json config.json \
      --audit "$WORKLOAD_SHA" --access access.json --log fresh.jsonl \
      --log-sha256 "$LOG_SHA" --proof review.json --proof-sha256 "$REVIEW_SHA"

Include `workload_sha256`, `run_id` and `checks` in the packet. For each SQL
case capture cold and warm results on api, json and sse. Record case, channel,
cache, player, status, value, release_id and a distinct trace_sha256. Normalize
unsupported requests to unavailable with null value and the expected release
identity. Preserve underlying response traces and verify their meaning.

The `recovery` object identifies the candidate project, releases_sha256,
reviewer, signature_reference, distinct source and copy, started, restored and
cleaned times, cleanup_reference, source_unchanged and private_verified flags.
Supply `before` and `after` by season with games, team_rows, player_rows and
SHA-256 fields for objects, rows, keys, games and scores (suffix `_sha256`).
Use canonical sorted exports for both sides. Preserve the original archive.
See `test_pinned_archive_review` for a synthetic packet example.

Reconcile every job ID and its principal with cloud audit records. This
offline check verifies evidence consistency. It cannot establish the origin
of a receipt, grant access, or authorize a rollout.
