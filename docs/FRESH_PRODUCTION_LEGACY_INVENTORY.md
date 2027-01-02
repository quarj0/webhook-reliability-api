# Review-only legacy aggregate evidence for a fresh production launch

The owner reports no actual customers and accepts a fresh account launch.
Do not clear the live database. Preserve the exact old database, receiver keys,
billing history, deployment and verified backup. A new distinct empty logical
database on the already authorized provider may be considered after separate
owner approval of actual provider capacity/cost and restricted roles. The
ordinary rolling controller and historical overlap bridge requirements are
not weakened; this is a separate deliberate no-overlap launch.

## First read-only step

This script is built specifically against the known serving Django
4552257e5bde3a27531fddf874589ad0f4b36532 schema. From the trusted VPS,
reconfirm the actual serving slot, full container ID and immutable image
with the existing historical serving observation helper. Refuse any drift
or unknown serving runtime. From that exact running container only (no new
container or credentials), stream the reviewed immutable script over stdin
to `docker exec -i -w /app <exact-container-id> python -B -` with arguments
`--expected-database <independently-known-existing-DB-name>`
`--confirm read-only-legacy-obligation-inventory-only`. Never print a
database URL, cookie, token, signing key, customer row or Redis task.

The script opens a bounded PostgreSQL repeatable-read READ ONLY transaction,
requires TLS and exact expected DB, schema-qualified physical tables and
`row_security=off` (PostgreSQL errors if policy would filter, never grants
BYPASSRLS), reports aggregate counts and hashes of
actual database/server identity plus database OID, and current role
CREATEDB/CREATEROLE/superuser/bypass-RLS and preexisting Go role count.
It reports no actual provider quota or price. Existing unexpected new Go,
billing/event schema means no clean legacy-only conclusion. It then uses
scalar-only Redis reads against the configured legacy broker, including
configured Celery queues and priority buckets, unacked hash/index, and bounded
SCAN of unknown queue-shaped keys (not payload values). Unknown transport
options or incomplete scan fail. No writes, provider calls, delivery, account
deletion or data transfer.

A nonzero account/membership/source/key/project count is **not** proof of
customers: the owner must independently privately classify all such accounts
as his tests, without exporting personal rows. Successful paid charges,
prepaid credits, active non-Free subscriptions, unsettled or unknown charge/
refunds, active forwarding, pending/inflight or leased/wakeup events, unknown
held states and pending notification/support work block the simplistic
fresh-launch conclusion until independently reconciled. Failed/abandoned
charges and historical inbound receipts also need late callback review.
Even zero database payment rows do not prove Paystack has no pending external
settlement; explicitly confirm in the authorized provider's read-only
dashboard. No automatic charge/refund or cancellation.

The report is only a snapshot, not a writer drain certificate. On a separately
approved maintenance window: fence API/checkout/provider callbacks and all
public intake with explicit retryable 503, stop schedulers/recovery publishers,
inspect actual exact Celery active/reserved/scheduled workers (control
inspection may send a transient broker control message, not a task), drain
without purging or forced killing, then stop old API/worker/beat/recovery roles.
Enumerate actual Hookstride host services including direct/legacy private
routes and outside writers. Repeat equivalent aggregate DB/broker checks
after the last writer stops under existing shared production traffic lease;
DB session count, zero persistent queues and absence of active processes
must be independently reconciled. Never confuse the read-only result with
permission to modify the host. Keep the old database/runtime available only
for pre-public-write rollback, with no ordinary controller restart between
phases. Revise actual candidate deployment and future rollback authority
separately.

On the fresh database use a new scoped credential and distinct actual OID
and DB identity, proven empty; do not import old customer/source/API tokens
or test accounts blindly. Existing cluster-global Go role names must be
proved pristine and exact restricted grants reviewed; do not elevate old
application role. Before public traffic, prove old session/key/token rejection
and old unknown signed provider callback cannot grant credits in the new DB,
exact v1/v2 synthetic fixture readiness with no actual external delivery or
charge. Once a new public write or external effect is possible, automatic
rollback to the old DB would lose new work: fail closed and proceed forward
or explicitly reconcile both DBs, never silently overwrite either database.

These checks are independent of deployment and do not authorize creating a
database, credentials, migrating, clearing, stopping, publishing or routing.
