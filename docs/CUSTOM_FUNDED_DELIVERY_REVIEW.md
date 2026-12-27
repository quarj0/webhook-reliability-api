# Review-only Custom funded HTTP delivery authority

This depends on the actual paid-period source/target witness and immutable
funded debit. Nothing is installed by the normal data-plane initializer.
No actual runtime grants, charges, provider configuration or live deployment
are part of this review. The isolated same-database PostgreSQL fixture makes
the same source/target rows, actual scoped worker credential, Go worker and
loopback HTTP receiver real; production and the current split-db DEV remain
unchanged. The latter needs a separate isolated same-DB billing QA profile.

The new Go project worker inspects the exact complete schema and its function
permission at startup: no customer workspace or deployment feature flag.
An unchanged legacy schema has no extra acceptance/dispatch query; a partial
Custom runtime refuses commissioning rather than treating paid work as legacy.
Checkout/runtime readiness must stay false until the reviewed full schema,
worker artifact, restricted roles and independent publisher receipt exist.

The dispatch gate checks actual session login, current project epoch, exact
destination, leased event and live token, and immutable funded receipt scope.
One serial workspace-wide rolling second counts permit authorizations across
projects and historical periods; a current eligible paid Custom period sets
the cap for all funded backlog, never adding rates. Once no current eligible
period exists following definite stop or expiry, funded delivery uses its accepted
rate snapshot. If current rate evidence is inconsistent, target authority lease
is stale or relevant source/target rows are locked, the conservative 50/s floor
prevents any stale higher entitlement without stopping already-funded delivery. Retry and
duplicate lease gates do not debit credits. A lost gate response cannot start
another HTTP attempt under the same lease. The permit is reserved after
destination concurrency and before circuit acquisition so workspace pressure
does not manufacture receiver errors or circuit state. A rare later circuit
or request-preparation refusal may consume rate capacity conservatively, not
paid credits. This is a dispatch authorization cap, not a wire-throughput SLA.
Marks cannot be modified or removed before expiry, and both dispatch and
retention jobs bound their cleanup.

Funded HTTP terminal retention uses the original per-event accepted timestamp
and purchased retention, including the last attempt's retention horizon.
It never uses a later downgraded project plan for accepted Custom work.
The guard rejects early event or attempt erasure even if an old selector tries.
Ordinary non-Custom retention uses the existing project policy unchanged.
The current scope is Custom HTTP outbound only. Inbound fan-out (one charge
per distinct accepted notification), polling stream retention and manual
replay need their own exact origin/mapping integration; no such readiness
claim is made here. Existing already-funded polling/retry paths are untouched.
A true same-DB renewal/downgrade end-to-end fixture needs the reviewed closed
period reconciliation/publisher first; the current query selects one current
eligible paid period or old funded fallback and never sums capacities.

The funded debit/dispatch ledger is not payload retention. Before commercial
activation, independently test bounded long-term evidence compaction and
scoped account erasure after reconciliation, automatic publisher/source stop,
real multi-project throughput and exact mixed paid-period rollover. No live
ledger or runtime authority is modified by this draft.
