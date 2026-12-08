# Direct billing snapshot prerequisite

This migration adds a nullable field without backfilling historic charges. The
two existing checkout surfaces write versioned terms before contacting Paystack.
The already-verified charge reference, amount and currency must still match
before settlement. New grants no longer depend on the currently displayed
offer. The application is still on its existing offers.

**Do not change the production catalog at this stage.** While old checkout
processes are running or unsnapshotted references can still succeed, identical
amounts do not distinguish one Flex grant from another. Before a separate
catalog release, verify all checkout replicas are snapshot-aware; pause new
checkout while leaving webhooks and verify available; account for every legacy
reference that could still succeed, without inferring quantity from amount. An
unverifiable reference blocks the cutover. Use only independently established
provider identity and authoritative original terms. Preserve existing paid
periods, saved quotas and grant balances.

Before any rollout, rehearse the additive migration and verify checkout,
duplicate verification, and full/partial refunds against disposable
PostgreSQL and a mock or isolated test provider. Do not change provider keys.
Rollback the active offer only on a **snapshot-aware** version, and keep the
column; once it contains purchases, reversing the migration or rolling back to
a binary that ignores snapshots can drop or misapply purchase terms.
