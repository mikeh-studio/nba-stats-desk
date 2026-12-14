# Ask accounts, Saved, Following and model usage

Guests can use Ask. Google sign-in adds a private library that follows the
account across devices. A user can save an entire answered chat from the tab
menu or a single question beside its answer. Opening a saved item reads its
text snapshot, including the reported season, source and data-through date
when available. Report labels exclude seasons used only for a comparison.
A verified publication supplies its own season and coverage date.
An explicit save is the only operation that copies a guest item into an account.
Signing in through the header or Saved switches to a fresh account workspace.
Starting a save while signed out keeps the current chat open during sign-in
so the selected item can finish saving. Guest history stays in the browser.

## Configure the service

1. In the [Firebase console](https://console.firebase.google.com/), create a development project (or add Firebase to a selected Google Cloud project). Analytics is optional for this feature.
2. Open **Project settings → General → Your apps**, choose the **Web** icon, and register a name such as **Stats Desk Dev**. Hosting is optional. Copy the four public values from the SDK configuration below.
3. In **Build → Authentication**, choose **Get started → Sign-in method → Google**. Enable Google, choose a project support email, and save.
4. In **Authentication → Settings → Authorized domains**, add `localhost` for local testing. Add the actual deployment hostname in your production project when ready.
5. Open **Build → Firestore Database → Create database**. Choose the default database, a location appropriate for your service, and production rules. Use a dedicated database for these server-owned collections.
6. In Google Cloud IAM for the Firebase project, authorize the backend service account as described below. Use the existing backend identity when it also needs the NBA warehouse. Keep the two project IDs distinct if your NBA data and Firebase accounts live in different projects.

Provide the following runtime environment variables. The first four are the
public values from the Firebase web app configuration. Account features are
opt-in. Guest Ask continues to work when these settings are absent.

| Variable | Firebase value or example |
| --- | --- |
| `NBA_FIREBASE_API_KEY` | `apiKey` |
| `NBA_FIREBASE_AUTH_DOMAIN` | `authDomain` |
| `NBA_FIREBASE_PROJECT_ID` | `projectId` |
| `NBA_FIREBASE_APP_ID` | `appId` |
| `NBA_ACCOUNT_ORIGINS` | Exact external origins, comma separated, e.g. `https://stats.example.org` |

For the development preview, export the public configuration in the shell that
launches the server. Substitute the values from step 2.

```sh
export NBA_FIREBASE_API_KEY='YOUR_WEB_API_KEY'
export NBA_FIREBASE_AUTH_DOMAIN='YOUR_AUTH_DOMAIN'
export NBA_FIREBASE_PROJECT_ID='YOUR_FIREBASE_PROJECT_ID'
export NBA_FIREBASE_APP_ID='YOUR_WEB_APP_ID'
export NBA_ACCOUNT_ORIGINS='http://localhost:8005'
```

Use HTTPS. For an on-device preview the service also allows an explicitly
listed loopback origin, such as `http://localhost:8005`. Open the preview on
the hostname registered with Firebase. The Firebase web SDK loads from
Google's versioned CDN when the sign-in dialog opens.

Run the service under an identity with Google Application Default Credentials
for the configured project. In the Firebase project, a custom role with
`firebaseauth.users.createSession`, `firebaseauth.users.get`, and
`firebaseauth.users.update` covers session creation, revocation checks, and
sign-out everywhere. Grant the service account **Cloud Datastore User**
(`roles/datastore.user`) for the dedicated Firestore database. For local
testing with a service account, use [keyless service account impersonation](https://cloud.google.com/docs/authentication/set-up-adc-local-dev-environment#service-account-impersonation).
On Cloud Run use the attached service account. Keep the service account identity on the server. The browser talks to
FastAPI for all private data and receives an HTTP-only session cookie.

This application uses Firestore only through the Admin SDK. The server-only
database rules are in [infra/firebase/firestore.rules](../infra/firebase/firestore.rules).
They deny direct client reads and writes across a dedicated database.
For an existing shared database, review its complete ruleset first. A broader
matching allow rule can grant access to the Ask collections. Build the app
with its updated runtime dependencies before enabling account features.
The production host's locked wheel assembly requires its normal dependency
refresh before release.

Restart the updated app and visit the configured origin. `GET /api/account`
should show `enabled: true` and `user: null` before sign-in. Save a question,
sign in with Google, and open **Saved** in a second browser signed in to the
same account. Sign out and check that the private list disappears.

See [Firebase IAM permissions](https://firebase.google.com/docs/projects/iam/permissions),
[Firebase session cookies](https://firebase.google.com/docs/auth/admin/manage-cookies),
[Firestore access through IAM](https://firebase.google.com/docs/firestore/security/iam),
and [Firebase web configuration](https://firebase.google.com/docs/web/setup).

## Storage and ownership

FastAPI verifies the Google session and checks revocation. At login, the app
requires a verified authentication time no more than five minutes old. It allows
up to five seconds of clock drift ahead of the server for this timestamp.
Firebase token validation and expiration checks are unchanged. Saved requests
also bind to the account last displayed in the tab. Account changes require the
client to reload its account state. A stale Ask request stops before inference.
The user can resubmit after the session refresh. If a save fails during a
session change, the failure message remains visible after the refresh. Logout
clears the local session, and sign-out everywhere revokes existing Firebase
sessions. Existing guest history remains local and retains its existing access
restrictions. The scoped runtime and offline PTS rehearsal keep their existing
route restrictions and run as guests. They ignore account cookies from
other services on the same host and reject signed-in Ask identities.

If the account check fails while a signed-in page is open, Ask hides the
workspace, closes metric details and offers **Retry account check**. Unsaved
work stays in memory until a successful check confirms the same account or
clears the workspace on sign-out or an account switch. Reloading the page
still discards unsaved account work. A sign-in notification from another tab
also rechecks the owner before clearing anything. When no signed-in owner is
known, a failed check leaves guest history and Following in browser storage.
Ask retries on focus and keeps guest chats open if the user is still a guest.

Saved answers display as text. Markdown line breaks written as `<br>` become
newlines, and literal angle brackets stay intact. HTML report tables and
documents are rejected.

Saved items live in `ask_accounts/{sha256(uid)}/saved/{item_id}`.
Saving the same source again updates its snapshot; repeated identical saves are
idempotent. The library holds up to 100 items per account, 32 answered turns per
item, and 100 KiB per request. Each turn can record a season label of up to 128
characters, including the complete list for multi-season answers. Larger chats
can be saved as individual questions. Search runs within the verified owner's
library. The account API does not accept an owner supplied in the request body.

## Following

A watchlist holds up to eight players, keyed by player ID across seasons.
Open **Following** in the header to search, open a current profile or unfollow.
Each guest browser retains its existing Compare selections locally. A legacy
selection without a name shows its player ID. Signing in switches to a separate
private list. Guest selections stay on the device and return after sign-out.

The server reads one document at
`ask_accounts/{sha256(uid)}/preferences/following`. Both `GET /api/following`
and `POST /api/following` require the authenticated session and matching
`X-Ask-Account` header and return `{"players": [...]}`. Writes also require
the configured origin and the same request header checks as Saved. A write
sets the requested membership atomically, so repeating a request is safe.

```json
{"player_id": 101, "player_name": "Avery Example", "following": true}
```

Only the ID and a display label are stored. The label is client-supplied and
must never be used as evidence or as an identity for a statistics query.
Opening the list requires no model or warehouse call. Typing in the search
box uses the existing player search service. Following does not subscribe the
user to notifications or change league-wide highlights.

## Internal usage

Authenticated model attempts are recorded in the same account's
`usage_attempts` subcollection. Each record contains request and attempt IDs,
UTC time, model/provider, outcome and available token counts. Missing and
partial provider usage stay distinguishable from a reported zero. A provider
retry is another attempt; re-reading Saved consumes no model tokens.

With the runtime configuration and a read-authorized identity, run this
internal report from the repository root:

```sh
python -m scripts.report_ask_account_usage --uid ACCOUNT_UID --start 2026-12-01 --end 2026-12-07
```

Both dates are inclusive UTC dates. The report counts attempts by usage
coverage and sums known token fields. Inspect the application log event
`ask_account_usage_write_failed` when reconciling gaps. There is no public
usage endpoint, billing, or quota enforcement.
