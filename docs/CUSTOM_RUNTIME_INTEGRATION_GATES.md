# Custom paid runtime: release gates (dormant review only)

The paired source/target database proof remains mandatory. This follow-up adds a
reciprocal deferred source/target activation witness. First activation requires
a current unsealed and unconsumed target grant with matching active roster and
preparation snapshot/timestamps (not an independent hash recomputation); later
historical sealed/revoked evidence
remains valid. Checks the existing Go receipt roster,
requires exact old source/target seal, consumption, roster and usage receipts,
refuses overlapping unsealed versioned Team/Flex target lots, and refuses
transition until old held events have actually finalized under their existing
terms. No prices, payment, live route, schema deployment or grants are enabled.
All three readiness helpers remain false. The actual current DEV split-DB
topology cannot use this same-DB prototype; no fallback may invent a local
paid clock when target authority is remote. A real cross-DB admission protocol
requires a separately reviewed durable pending/target-proof handshake.

## Admission integration map

* `store.go acceptTransaction` and optimized `acceptOne`/`single_commit.sql`:
  reserve existing scoped receipt first. For new paid-model work capture exact
  original uncompressed payload bytes before `normalizeDeliveries` replaces
  JSON with canonical spelling; do not change old purchased policy. Persist
  bounded raw byte count and immutable policy per accepted destination event.
  Keep the existing scoped receipt fingerprint/idempotency semantics. A
  duplicate returns the original receipt with no new debit even if the original
  transport representation differs in whitespace. Avoid using JSONB size, TOAST
  or rendered byte count for original admission. The paid-model weight is
  `max(1, ceil(raw_bytes / 65536))` and refuse raw payloads above 262144 bytes.
* `fanout.go`: all accepted destination events and receipt rows plus their
  summed units debit in one existing transaction; failure rolls all back. No
  partial fanout acceptance or double debit after uncertain response.
* `inbound_store.go`/`inbound_batch.go`: reserve current signed source receipt
  and exact current activation/config scope, then one meter entry per distinct
  original raw accepted notification (`msg.Body`, before route transform), not
  per routed fanout. Preserve the authenticated receipt identity even with zero
  matches; source batch/provider retry fingerprint rules remain unchanged.
* `replay.go`/private dashboard replay/destination test and bound mTLS share
  the validated mutation paths but require individual exact regressions. Manual
  replay is a new accepted event; meter its actual regenerated uncompressed
  bytes as a new request, not a reconstructed historic wire size. Preserve old
  funded retries, automatic replay, and idempotent duplicate behavior; no
  additional debit for existing event ID. Old customer terms remain unchanged.
* `credit_hold.go`/`credit_hold.sql`: current `items>=units` schema assumes old
  unit weight; cannot simply reuse its calendar release debit for up to four
  units per accepted item. Persist exact non-payload per-receipt original raw
  size/policy before holding, including no-route inbound receipts. Bounded
  capacity still counts actual item/byte storage separately from weighted debit.
  Expiry retains metadata only and never charges. Release uses compatible
  paid-model capacity, paid authority freshness, original terms and same scoped
  receipt identity, all in one transaction. Legacy hold release/expiry remains
  on original terms. Legacy grant seals and old hold admission share a row
  lock; transition rechecks every `state=held` row after the seal, including
  logically expired but not scrubbed. No silent repricing or forced eviction.
* Strict meter ledger identity: actual persisted event ID or exact scoped
  inbound receipt ID + kind, workspace/project/period/target and policy, immutable
  raw bytes/units/acceptance time and durable bounded retention metadata. No
  caller-supplied standalone debit authority. Debit and receipt/outbox commit
  atomically under correct project/key/source/target and period/project roster;
  parent grant balance is exclusive and never negative. If exact supported
  paid authority is absent or stale, fail closed with real retryable refusal,
  not legacy fallback or fabricated accepted receipt.
* Funded delivery/worker/polling: snapshot purchased retention/rate policy on
  funded receipt. At expiry/revocation no new purchased intake, but previously
  funded delivery/retries remain valid. Independently verify exact destination/
  project/workspace and lease/epoch; do not use wall clock period expiry as a
  reason to drop already funded work. Rate applies to actual workspace-wide
  dispatched capacity, not per project multiplied. Retention is accepted-event
  snapshot, not today's subscription. Check delivery detail/export/analytics/
  deletion reads against same owned scope and retention. No premature charge
  or fabricated SLA.

## Required acceptance

Actual PostgreSQL concurrent boundary/rollback/late-refund/session-revocation
proof with restricted roles and every route above; exact raw-size values 65536,
65537, 262144, 262145; fanout summed units, inbound zero/fanout distinct IDs,
old/new idempotency, simultaneous projects, full/exhausted holds, 24h expiration,
no duplicate debit/release, worker/lease rate and scoped retention/erasure.
Actual paid source receipt + target ledger reconciliation before renewal or
legacy restart; no arbitrary source-only settlement stamp. Exact source/target
readiness and mutually exclusive versioned Flex/Team lots. No integration or
real charge until the actual deployment topology, bounded pressure, role
separation and all mandatory native hosted checks prove the contract.
