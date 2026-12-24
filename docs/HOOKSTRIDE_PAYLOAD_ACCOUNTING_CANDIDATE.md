# Payload-credit and retained-byte authority candidate (review only)

Dependency: #1193 (including #1191–1192's bounded JSONB materialization and
historical receipt safety). The SQL under
`dataplane/experimental/payload_meter_and_retention_budget.sql` is compiled
only by the disposable Go test binary. No schema bootstrap, application
role grant, merchant payment, live config, dashboard integration, or
production migration executes this SQL.

## Implemented transactional primitives

* An explicit approved offer ID and immutable per-purchase lot policy choose
  legacy `event-v1` or new `payload-64kib-v1`, not compression ratios or a
  client's claimed plan. The candidate function has no public/API grant,
  requires the exact active production workspace/project mapping, and
  records a distinct immutable scoped acceptance receipt. The existing
  accepted-event count and candidate credit-unit count are separate. Each
  invocation is one already-authorized logical acceptance. The caller must
  select a lot under authoritative entitlement and provide the exact existing
  receipt identity/fingerprint. Existing receipts confirm original units
  regardless of a newly selected lot. A competing receipt on a different
  lot cannot debit twice. An exhausted lot, conflict or rolled-back outer
  transaction leaves neither a candidate debit nor an accepted event
  (when called in that same actual acceptance transaction).
* An independently reserved **materialized logical payload byte** budget
  tracks actual stored JSONB copies at the workspace level. Commissioning
  the initial allocation refuses any nonempty mapped workspace rather than
  assuming old data occupies no storage; reconciliation for old project rows
  is intentionally not implemented in this fixture. Explicit empty baseline
  enrollment for future projects validates the exact mapping. Newly inserted
  event payloads, including transformed and fan-out copies, reserve size
  atomically with the existing acceptance transaction using the bounded
  JSONB calculation from #1192; payload updates and deletions converge the
  row ledger. A full or unavailable cap produces 503/Retry-After (not quota
  exhaustion and not a credit hold), aborts the entire acceptance, and never
  deletes or shortens existing retained data. A conflicting cap-row lock
  uses NOWAIT and returns distinct retryable 503/Retry-After: 1 instead of
  introducing a blocking edge into the existing grant/runtime/stream graph;
  failed expiry/retention similarly rolls back and can be retried. Grouped intake falls back to
  separate adjudication rather than rejecting every peer in a group.
* Native compression and fair retention PR #1202 are independent. This
  candidate accounts actual materialized logical bytes before compression,
  not physical DB/WAL/index/backup size or billable input units. No cap
  amount has been invented. An actual commercial plan must reserve those
  other direct costs and negotiate its byte budget.

Tests use real isolated PostgreSQL and actual public Go v2 single/fanout
HTTP paths and signed custom inbound with transformation. Tests cover
cross-project workspace contention and unrelated workspaces, legacy/new
mixed lots, single immutable same-key charge under concurrent requests,
receipt conflict, exhaustion and rollback including actual Go event
acceptance, transformed copies, ordinary terminal retention preserving
deduplication receipts, deterministic cap→grant / grant→cap inversion with
NOWAIT rollback, and real credit-hold creation/release/expiry (including
failed expiry retains payload and reservation). Static and hosted tests do not imply that a new
commercial Plan is active.

## Exact release dependencies; do not enable in isolation

1. #1181 versioned commercial offer and immutable purchase terms; #1184
   non-payable metered/renewal consent; #1176 signed quote and #893 candidate
   pricing schedule. None currently commissions payable lot allocations.
   Store the actual purchase policy ID, grant/contract version, term expiry
   and consent with each old/new lot; preserve legacy lot semantics. Design
   authoritative selection and atomic mixed/same-policy multi-lot allocation
   before allowing one acceptance to span purchased lots. No silent partial
   consumption when a sized lot has insufficient units.
2. Existing Django `consume_event_quota` in `apps/webhooks/usage.py` uses
   quantity for both product event count and charge across Team periods,
   calendar Free and Flex subscriptions. Go `monthly_usage.accepted`
   simultaneously acts as telemetry and escrow debit, and
   `apps/billing/go_escrow.py` projects consumed counts. A safe release
   must introduce distinct counters throughout Django usage, Go escrow
   reservation/reconciliation, monthly and account charts and owner reads.
   Do not overwrite historical event counts with sized credit units.
3. Go `accept_single_event` (+1), grouped outbound/inbound SQL
   (`count(*)`), transaction acceptance (`len(items)`), inbound
   (`charged++` per authenticated upstream notification), and replay
   paths must call the same approved lot allocation authority inside the
   existing exact receipt transaction. Preserve the same-key retry before
   charging and do not reconstruct historical payload bytes from JSONB.
   Store authoritative accepted canonical outbound or signed inbound
   pre-transform bytes (per authenticated batch notification), not the
   materialized storage copies. Imported/historical missing evidence remains
   unknown. No fan-out or automatic retry charge introduced here.
4. Credit-hold currently requires `items>=units`, both bounded to 1,000,
   and releases only an exact previously reserved unit delta. This must be
   versioned to distinguish physical retained slots/bytes, original
   accepted event count and purchased charge units before sizing units.
   Preserve charge policy across hold/release/expiry; no credit debt or
   cleanup refund of already paid event charges.
5. Allocate a workspace byte budget between Django and Go databases with
   independently reserved authority, not duplicated capacity on each.
   Reconcile existing retained/pending/held/polling data in scope without
   scanning materialized historical bodies unboundedly or deleting in-policy
   data. The empty baseline guard deliberately cannot do this alone.
   Define owner-approved cap replacement, usage reconciliation, event-row
   and receipt lifecycle/account-erasure dependencies, backup/restore,
   old-revision compatibility and safe rollback. Use PostgreSQL role grants
   no broader than existing authenticated intake/worker scope.
6. Unify lock order before installing the guard on real workloads. Funded
   writes currently insert events before charging escrow, while credit-hold
   reservation can lock escrow before inserting held payloads. Insertion
   triggers lock the retained workspace budget; the eventual release must
   use one consistent project/workspace/cap/grant/lot/receipt order across
   all paths and validate concurrent grouped intake, hold release/expiry,
   poll lease and replay. The isolated candidate takes cap rows with NOWAIT so pressure
   cannot introduce a new blocking cap wait cycle; the distinct retryable
   response does not falsely mark acceptance. The exact workload and retry
   behavior under contention remain a release gate. Deadlocks must roll
   back/retry rather than confirm an event.
7. Measure physical retained capacity and operating margins on the actual
   topology (including large incompressible payloads, fan-out, WAL, vacuum,
   monitoring, storage, backups, future AWS and paid providers). Agree the
   cap separately from pricing. Only verified contractual limits may reject
   **new** admission with a clear retry response; do not retroactively
   purge accepted events.

This candidate supplies useful reviewed components rather than claiming
that the currently deployed billing meter is size-aware. No customer data
or balances have changed.
