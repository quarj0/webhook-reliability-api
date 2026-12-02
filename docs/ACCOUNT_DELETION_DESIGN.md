# Account deletion

Expose **Delete account** in dashboard account settings after the purge can
complete across Django, Go, and backups. Account settings should identify the
signed-in user, the workspaces that will be deleted, and any workspaces that
require an ownership transfer before deletion.

## Email and browser verification

1. Require a recently verified session and the user's existing MFA where
   configured. Generate a random, short-lived, single-use token. Store its
   digest with the user ID, requesting session ID, and a digest of a random
   browser nonce. Set the nonce as a secure, HttpOnly, same-origin cookie.
2. Send the link to the verified email already on the account. Use the trusted
   application origin and put the token in the URL fragment to keep it out of
   HTTP requests and access logs. The link opens a confirmation screen. Email
   previews and GET requests perform no deletion.
3. The confirmation POST requires the original active session, nonce cookie,
   valid token and a same-origin request. It denies a different browser
   profile, an expired or revoked session, or a used token. This proves
   possession of the initiating browser session. It cannot attest to physical
   hardware identity.
4. Consume the token and record the deletion request in one transaction.
   Concurrent confirmations must enqueue at most one purge. Apply rate limits
   to requests and confirmation failures. Invalidate older requests when a
   new link is issued.

## Scope and execution

Proposed ownership rule: purge the user's identity, credentials, sessions,
and MFA records. Purge personal workspaces where they are the only member.
Remove their membership from workspaces with another owner. If they are the
last owner of a workspace with other members, require an ownership transfer
or a separate explicit workspace deletion. Display the exact scope before
confirmation.

Revoke access and stop acceptance in both runtimes before the purge. Block
configuration refresh from reintroducing the project while deletion is in
progress. Allow in-flight attempts to terminate before deleting their state.
Run the purge as durable, retryable work with one deletion state per account.
Confirm completion only after every store has acknowledged its part.

- Django: remove owned projects, keys, destinations, incoming sources, routing
  and deduplication data, delivery history, alerts, and usage within the
  confirmed scope. Handle protected relations in dependency order. Review
  subscriptions, payments, refunds and audits for retention requirements.
  Nulling a foreign key alone does not erase support content or personal data.
- Go: erase leased and queued work, attempts, events, receipts, usage, keys,
  encrypted destinations and project configuration. The independent config
  database needs a separate acknowledgement. Its rows do not follow Django
  cascades.
- External stores: inventory email, billing processor, telemetry and backups.
  Review the retention schedule and privacy copy before exposing deletion.
  Existing encrypted database backups can still contain historical records.
  A restore procedure must reapply deletions before database access resumes.
  If the product requires immediate irrecoverability even from retained
  snapshots, add account-scoped cryptographic erasure or another verified
  mechanism before making that promise.

Verify wrong user, wrong browser profile, expired link, email preview,
concurrent confirmation, revoke during deletion, shared workspace isolation,
partial failures across the two databases, failed worker retries, and backup
restore without account resurrection.

## Staging and activation

The API and scheduled worker are disabled by default. The dashboard changes
can deploy before activation. Commission the journal and offline restore
procedure in staging before enabling them for customers.

- Configure the trusted HTTPS frontend origin and a separate PostgreSQL
  erasure journal. Supply its DSN and a stable dedicated HMAC key through
  `HOOKSTRIDE_ACCOUNT_ERASURE_JOURNAL_DSN` and
  `HOOKSTRIDE_ACCOUNT_ERASURE_JOURNAL_KEY`. Provision the separate identity table
  `hookstride_erasure_journal_identity (id uuid PRIMARY KEY)` with exactly one
  independently recorded UUID before initialization. Pin it using
  `HOOKSTRIDE_ACCOUNT_ERASURE_JOURNAL_ID`. The runtime and recovery roles must
  have read-only access to the identity table. Initialization, confirmation and
  offline replay reject missing or mismatched identities. Keep the journal and key outside
  Django and Go database snapshots, with independent operational backups.
- Configure `HOOKSTRIDE_ACCOUNT_ERASURE_GO_DATABASE_URL` for the Go database
  that stores the projects eligible for erasure and initialize its current
  schema. Verify that the private database endpoint is reachable from the
  Django staging worker. Use the approved financial retention period in
  `HOOKSTRIDE_ACCOUNT_ERASURE_FINANCIAL_RETENTION_DAYS`. Deploy the API,
  worker and scheduler with the same settings. The staging Compose passes the
  values through from Coolify runtime environment variables.
- With public access still disabled, enable
  `HOOKSTRIDE_ACCOUNT_ERASURE_ENABLED` in the operator environment and run
  `python manage.py process_account_erasure --init-journal`. Verify email
  delivery and test confirmation with a disposable account. The scheduled
  `process_confirmed_account_erasure` task drains and purges confirmed jobs.
  Its nonzero results are actionable and must reach the operator.
- Before serving any restored database, keep APIs, sync and worker processes
  stopped. Apply current schema migrations and run
  `python manage.py process_account_erasure --restore-offline` with the live
  independent journal pointed at the restored data stores. A nonzero return
  blocks release of those stores. Keep erased account scopes in the journal
  for at least the lifetime of any snapshots from before their erasure.
- Settled payment and processed refund facts are held separately with expiry.
  A pending payment or unresolved refund blocks confirmation until resolved.
  Confirm provider-side, backup, or legal retention timelines independently
  of the active-data purge.
- For a Go pilot with file-based incoming sources, retire its deployment secret
  entries as part of erasure. The database purge cannot remove configuration
  kept in Coolify or third-party provider settings.

## Staging private Go connection

Before deploying either updated staging Compose resource, an operator must
create `hookstride-staging-erasure-db` as an internal Docker bridge on the
shared Docker host and verify `Internal=true` and `Driver=bridge`. Both
build and registry Compose variants reference this pre-existing external
network, so neither resource owns or removes it. Only the Django Celery
worker and the authoritative staging Go PostgreSQL service join it. Do not
publish PostgreSQL ports or attach the Go delivery worker, API, dashboard
or proxy to this bridge. An existing non-internal bridge is not acceptable.

Use a distinct non-owner LOGIN role with schema USAGE, database CONNECT,
SELECT on the escrow authority, SELECT/DELETE on the exact purge tables,
and column UPDATE(active) on projects. Keep the role password private.
The worker connects to `hookstride-go-erasure-postgres:5432/hookstride_go_staging`.
This is the existing private staging PostgreSQL transport, not a production
TLS configuration. Production and offline recovery requirements remain
unchanged. Verify network membership and read-only database/role/schema
checks from the worker after both deployments, before enabling erasure.
The API needs the independent journal, not direct Go database access.

## Production database topology (release requirement)

Use the existing VPS PostgreSQL application database for both Django and Go,
with Django tables and the Go `hookstride_data` schema separated by database
roles and grants. Do not provision another application database for Go.
Before production promotion, verify schema initialization, restricted roles,
capacity, application migrations, backup/restore and existing Go data cutover
against a disposable copy. Never copy staging customer/test data into production.
The erasure journal remains outside the restorable application snapshot so
recovery cannot resurrect deleted accounts. The staging bridge above is not a
production deployment requirement. This document records the requested target;
it does not perform the production migration or enable erasure.
