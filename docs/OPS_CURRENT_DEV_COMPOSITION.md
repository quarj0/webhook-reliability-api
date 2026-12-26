# Review-only Ops composition on current backend-dev

This stage is based on the verified DEV revision 9609fcd873ca21b1fd36be3cac20ba58ddc9f8df.
It is not an authorization to merge, apply schema, configure roles, activate hold
actions, or publish production. The old #992 candidate is valuable source and
isolated proof, not a valid production cutover: its latest-main ancestry gate must
remain enforced.

## Stage 1: additive Django ownership and hold schema (this candidate)

Current DEV owns webhooks migration 0026_scoped_project_resource_keys. The
unmerged #992 hold prerequisites were 0022_django_delivery_hold,
0023_account_activation_revision and 0024_django_hold_publication_fence, names
already occupied by different current-DEV history. Do **not** rename or replace
any existing identity. The new migration 0027_ops_django_hold_prerequisites
combines those unmerged schema operations: nullable, exact-unique workspace or
destination hold; an account database default and monotonic PostgreSQL activation
revision; and the matching advisory publication-lock trigger. Existing legacy
writers can still insert accounts without the new field. No hold row is seeded,
new API route added, or worker consumption changed. Runtime consumers are still
missing; no operational readiness is claimed.

Disposable PostgreSQL tests exercise upgrade from exact 0026, legacy writer
compatibility, no-op independent disable and revision reset refusal, empty
rollback/reapplication, exact scope constraint, and actual shared lock waiting on
a publishing transaction. Rollback locks the table before checking emptiness and refuses removal while any hold record exists. The test
exercises that refusal, then an empty synthetic rollback. Real holds require
separate authoritative release/reconciliation; never drop an active fence.

## Remaining review stages (not included)

1. Compose the bounded Django worker shared-lock claim predicate and
   reconciliation selector against independent current DEV runtime changes.
   Test uncommitted publication vs claim on real PostgreSQL, no new attempt,
   unchanged usage, receipt recovery, foreign workspace/destination, and backlog
   release. Do not enable hold controls yet.
2. Reconcile the remaining #992 additive model migrations with exact immutable
   production identity inventory: operator_dashboard currently 0001 only;
   support current 0014_explicit_human_handoff conflicts with stale 0013
   waiting-on-customer; billing current 0007 credit-hold notification conflicts
   with stale 0006 target-capacity evidence; webhooks stale 0021 quota override
   conflicts with scoped keys. No existing identity should be renamed or reused.
   Sequence distinct review candidates, preserving ledger/purchase semantics.
3. Compose exact protected Staff/Access allowlist and supervisor action routes
   with claim-fence #1265, confirmed destination/workspace projection fix, and
   current public API v2/Go runtime. Test legacy disabled flags, stale versions,
   independently disabled state, pending requests, audit/receipt/idempotency,
   scope, private route inventory, and no raw secrets. No public Ops alias.
4. Keep aggregate #1266 separate, reader uninstalled until exact canonical Go
   schema/target and restricted execute-only private reader are independently
   verified. Private destination/workspace publisher/worker/Go authority and
   real receipt/restore proof require actual reviewed composition and separate
   authorization. No customer suspension or payment/refund action for testing.
5. Before considering production, reconcile current main, the historical
   #1240 immutable migration inventory/default bridge, #1268 runtime route
   contract and #1270 versioned Go contract; replay actual latest-main upgrade
   gate and isolated backup/restore plus runtime authorization/negative proof.
   Never alter the latest-main ancestry check to mark a stale branch green.
