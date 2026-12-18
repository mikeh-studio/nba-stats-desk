# Durable workspace pilot

The default is off. Use `NBA_WORKSPACES=local` for the original session-only
demo or `NBA_WORKSPACES=sqlite` for a private, single-host pilot. The latter
shares one database across worker processes and survives restarts. Each
artifact is small enough to store with its run and audit receipt in a single
transaction. No object store, warehouse scratch table, SQL editor or job
runner is enabled. The current limits are stricter than the proposed limits
for remote materialization. This design assumes a trusted host, local disk
with working SQLite locks, a private OS account and encrypted storage.
Do not use a network mount, container-local replicas or a shared service.
Cloud Run and dyno markers disable this backend.

## Setup and identity

1. Configure the existing Firebase account session and allowed origins. Use
   one Firebase project per tenant. Identity Platform subtenants in a shared
   project are outside this pilot. A user must pass the verified Google
   session check, origin rules for writes and the account-header match.
   The workspace owner is a keyed digest of project and verified subject.
   The account header only detects account changes. A prompt, player ID or
   browser-local chat ID cannot select an owner.
2. Provision a private absolute directory (mode 0700, owned by the service
   account) outside the repository. Set `NBA_WORKSPACE_DIR` to this directory.
   Provide a stable random `NBA_WORKSPACE_SECRET` of at least 32 characters to
   every worker through the host's secret manager. Rotation invalidates
   bindings. Drain writes and plan deletion or an audited migration first.
3. Set `NBA_WORKSPACE_SNAPSHOT` to a permitted historical evidence snapshot,
   `NBA_WORKSPACE_SHA256` to the independent SHA-256 of the complete file
   and `NBA_WORKSPACE_UNTIL` to the approved offset-aware expiry. Use the
   same configuration on all workers. Snapshot membership and the internal
   checksum are validated independently. Do not include current-season data.
4. Install `access.json` in the directory by atomic rename. Restrict editing
   to the operator. Replace illustration values with approved records.
   No account IDs or policy files belong in source control.

```json
{
  "project": "fixture",
  "members": ["operator-subject"],
  "writes": false,
  "source": "replace-with-approved-digest",
  "until": "2027-01-01T00:00:00Z"
}
```

Start with operator-only reads. To enable approved creation, both
`NBA_WORKSPACE_WRITES=1` and `writes: true` must be set. Add only consenting
subjects to `members`. Check cost limits and independent isolation results
before enrolling users. Use the Account dialog in Ask. On each run the
owner approves the displayed players, phase, seasons, appearance count,
metric and optional ratio. Refresh is a new approval. The owner can reopen,
reproduce or fork a result and propose a draft for private review.

## Trust and denial tests

| Operation or fault | Enforcement |
|---|---|
| Sign-out, forged account header or disabled member | Reject access. Clear prior browser state on account change. Recheck the session at delivery. |
| Guessed workspace, run ID, cross-account replay | Look up owner before reading versions. Never return another account's results or existence. |
| Owner approval | Only the authenticated owner route creates a task. The caller supplies a retry key, title and bounded structured plan. Unknown fields are rejected. |
| Agent execution | The host supplies the verified session to `POST /api/workspaces/agent` and passes only the grant as JSON. Never give an external model the cookie, unrestricted HTTP client or owner endpoints. The grant alone is not an authentication credential. This is a host-mediated action, with no separate autonomous login. |
| Session rotation | Prior grants stop working under the new cookie. A newly authenticated owner can read existing results. Revoke the old session in Firebase when it must stop working. |
| Approval reuse, simultaneous workers | A ten-minute grant binds session, source, task, definition and run. The same key and task resume one run. A changed task is rejected. A committed retry returns the pinned version. |
| Worker death | A 90-second lease protects the single charge. After expiry the same grant can retry within the approval window. A new random token prevents the old worker committing. A crash during artifact insertion rolls back the entire publish transaction. |
| Withdrawal or expiry | Replace the policy pin or remove access on all workers before replacing source bytes. Recheck file identity, authorization and expiry on reads and retries. An open visible report polls every 30 seconds and clears on failed verification. An offline screen cannot be remotely erased. |
| Versioning and review | Retain the plan hash, definition, source digest, snapshot ID, game membership, counts, version and artifact hash. Reproduce recomputes and compares the hash. Refresh appends a version. Fork gets a new workspace and run ID with its parent's run ID. Draft proposals never modify the catalog. |
| Delete or cancel during calculation | Revocation denies the final commit. Deletion atomically removes versions and proposals, scrubs task bodies and leaves a private audit receipt. There is no workspace result stream or partial publication. |

One grant permits one calculation. Each account has two concurrent slots,
20 spaces and up to ten versions per space. The shared host permits eight
concurrent runs. A single action reads an approved file of at most 16 MiB,
reserves that much against a 2,000,000,000-byte UTC daily computation budget,
and produces at most ten rows and 256 KiB. All queries use local data with
zero warehouse billing. Result expiry is the earliest of 24 hours and the
source deadlines. Recipes and retry keys expire after 30 days. Opening an
expired version returns 410. Database cleanup runs before operations and
every minute while enabled. The audit table records purge, expiry and deletion.
An offline host cannot clean until restart. Before decommissioning, drain
requests, run `python -c 'from app.workspaces import cleanup; cleanup()'`
with the configured backend and verify pending cleanup and backup retention.

## Rollback and verification

Set `writes` false first. Revoke members or remove the policy to stop reads
as well. Quarantine the database, investigate private audit receipts, and
remove `NBA_WORKSPACES` to restore ordinary Ask independently. Unsetting
the feature does not delete existing files. Apply the approved retention and
backup policy separately.

Run `python -m pytest tests/test_workspaces.py tests/test_workspace_db.py`,
then `npx playwright test tests_browser/workspaces.spec.js tests_browser/ask_accounts.spec.js`.
The worker tests interrupt actual processes. The browser tests use synthetic
accounts. These checks do not establish production identity or operating costs.

## Emergency stop on the single host

Run the local module as the storage operator with the same environment
and database as every worker. There is no HTTP control endpoint. Default
`open` here only removes the emergency block. All deployment, access file,
identity, quota, approval and write checks still apply.

```sh
python -m scripts.workspace_control status
python -m scripts.workspace_control readonly --epoch "$CURRENT" --operator "$OP" --sha256 "$INCIDENT_SHA"
python -m scripts.workspace_control status
python -m scripts.workspace_control quarantine --epoch "$CURRENT" --operator "$OP" --sha256 "$ESCALATION_SHA"
```

Use the epoch shown by the latest status for each change. The two stop
modes can be entered directly from open. Each transition needs a distinct
receipt. Read-only cancels outstanding tasks and stops new grants, while
owner deletion and cleanup remain available. Quarantine also blocks all
workspace reads and marks every current workspace inaccessible even after
reopening. It preserves charges and expiration cleanup. Drain outstanding
responses, verify ordinary Ask, isolate backups and document the incident.
Do not restore a pre-incident database to bypass the stop.

After investigation, obtain an independent clearance and its SHA-256 via
a trusted channel. Check the signature and operator identities externally.
The JSON must contain `project`, the stopped `epoch`, `incident` equal to
the latest stop receipt digest, an independent `reviewer` and `resume` set
to true. The command checks bytes and scope. It does not authenticate the
human reviewer. A stale clearance fails and old grants stay cancelled.

```sh
python -m scripts.workspace_control open --epoch "$CURRENT" --operator "$OP" --sha256 "$CLEARANCE_SHA" --clearance "$CLEARANCE_FILE"
```

Test the current session, a different account, expired grants, fresh
consent and source withdrawal after restart. Stop records contain operator
labels and receipt digests. Apply the approved incident-retention policy
to this local log and its backups.
