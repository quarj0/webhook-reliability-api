# Release 2 dev reconciliation

This branch is staging-only. Do not merge it into main. Production promotion
remains PR #841. The exact previously deployed backend-dev graph has different
historical migration names for alert slots, provider retirement, delivery
timing, and typed route fields; preserve the original dev migration files and
apply additive bridges. The main candidate uses its separately validated graph.

The dev bridge keeps retired marketplace identity records archived, never
re-enrolls them, and converts existing typed routes to the rollback-safe
sentinel. Rehearse the exact old backend-dev schema on disposable PostgreSQL,
including historical billing, alert counters, typed routes, measured timing
and archived identities. Restore a pre-upgrade backup to a separate fixture.

Do not deploy until candidate CI, Go reliability/open-loop and dev-schema
acceptance pass. No live Paystack, Go admission freeze, production secrets,
or automatic data-plane activation is permitted as part of this merge.
