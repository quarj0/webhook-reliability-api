# Dormant mixed-lot same-database debit foundation

This review unit is not installed by the Go initializer and has no runtime
role grant, customer route or production activation. It shares the exact
workspace advisory lock with legacy escrow and Custom. Actual source/target
publication, activation, expiry, refund reconcile, hold and intake adapters
remain separate release gates.

Existing active eligible Flex residual is event-v1. A one-time reservation
can transfer the whole exact source balance only after all old source grants
are reconciled, the latest applicable old Flex target grant is exactly sealed
and its project scope agrees, actual paid versioned funding is pending, and
the target identity is the same database. A digest binds the actual source
subscription, original paid-record snapshots and observed balance. A source
balance deduction is **not** committed separately: a deferred constraint
requires the exact old and new target lots to be published atomically with
the verified purchase activation, otherwise the old balance and source
purchase roll back. Every new paid activation, even without a legacy
transfer, has its own deferred same-DB exact target-lot proof; no source
clock can commit without the published target. No publisher or source
command invokes this foundation.

Each receipt pins one policy; legacy event-v1 costs exactly one accepted unit,
new payload-64kib-v1 costs ceil(uncompressed bytes / 64KiB), min 1 max 4,
above 256KiB refused. Funding order: current Team included period first with
compatible same-policy Flex units if sufficient, otherwise eligible legacy
Flex before new Flex. Same-policy lots may jointly fund a receipt; never mix
different credit policies for one receipt. Receipt identity, project,
workspace, target, kind, exact raw size and digest are immutable. Automatic
retry/recovery is not a charge; the future intake adapter must provide one
canonical receipt per accepted outbound destination and one per inbound
notification, and manual new replay only. This function alone is not an
actual intake or delivery route, and a caller must never invoke it for an
automatic retry. Duplicate exact receipts return their prior evidence with
no debit. The only counter change is one persisted adjacent before/after
part per lot, unique on both balances; its atomic trigger applies the
exact delta under the workspace lock. Per-receipt sums are bounded by four
units. A full-lot sum/contiguity check is explicit offline reconciliation,
never the intake hot path. Scope/freshness is rechecked under public
account, project, subscription and paid authority row locks with NOWAIT
on conflicting source identity; retryable contention cannot spend. The
clock is read after locks and each part verifies current expiry.
Incompatible old/Custom grant, expired authority, malformed scope or
source stop refuses new debits. A source refund of the new purchase does
not revoke the independently grandfathered old Flex balance.

No direct runtime DML/EXECUTE grants; exact object ownership, explicit
table/column/function ACLs, default ACLs, effective privileges and broad
predefined-role membership are verified at installation. The intrinsic
NOLOGIN predefined identities are not treated as application principals;
any non-owner role that can inherit or assume them is rejected. Actual restricted publisher, source
reconciliation/old paid refund handling, mixed-lot activation and expiry
worker, hold release, source entitlement and route integration must be
reviewed before payment can be enabled. The source historical old allocation
must be reconciled by existing exact escrow rules; this unit refuses a
mismatched or unbound retained grant rather than guessing. Unexpired old Team
periods remain on their original authority; this foundation does not migrate
them unexpectedly. All tests are synthetic disposable PostgreSQL.

The dormant target also protects the reverse authority boundary: legacy grant opening/rebinding is refused while any versioned or transferred lot remains unsealed in the same workspace. The narrow owner trigger uses the shared advisory lock without altering the ordinary legacy debit path, has a fixed search path, and gives no publisher any new read or execute access. Existing sealed legacy budget rows continue to reject old monthly-usage debits. Actual retirement/reconciliation and restricted publication still require the later runtime unit.
