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

## Preflight for a future offer switch

Run `python manage.py check_production_billing_cutover` using read-only database
access from the reviewed, snapshot-aware production release. It returns only
aggregate counts, does not contact Paystack, and exits nonzero for any
unsettled direct row missing terms, invalid stored snapshot or active explicit
catalog override. Local failed and abandoned states are not proof Paystack
cannot succeed later. Settled historical rows without proof are separately
counted for conservative refund review; this check does not reclassify them.

Zero blockers are not approval. Before and while running the command, capture
the exact artifact digest for **every** checkout writer, temporarily prevent
new initialization from both console and Control API paths at their shared
routing boundary, and demonstrate existing initialization requests have
drained before querying. Keep verification and Paystack callbacks available.
Hold the freeze until the same snapshot-aware release serves the correctly
priced checkout and displays the matching offer. If any route, writer, or its
in-flight requests cannot be accounted for, do not activate.

For a blocked legacy reference, clean resolution requires a verified reference,
amount, currency, and original Paystack integration, plus authoritative
original terms (for example an immutable archived reservation, or provider
metadata independently shown to have been written by the trusted checkout
application before payment). Scope any later normalization to that exact
reference with separately reviewed provenance. A current catalog, price-only
match, key prefix, elapsed time, or a provider 'not found' under a different or
unverified integration never establishes original terms or terminal status.
Keep ambiguous payments resolvable; do not delete, relabel, or abandon them
to clear this gate. This command performs no normalization or activation.

## Standard v2 USD offers

The canonical frontend origin remains the normal production configuration.
For a dedicated live API where the frontend origin is absent, the billing-only
alternative is `HOOKSTRIDE_BILLING_USD_CUTOVER=standard-v2`. Leave it unset
until the checkout drain and ledger checks above pass. It has no effect on
explicit frontend origins or operator catalog overrides. It requires DEBUG off,
the canonical API hostname with only optional loopback aliases, and a live
Paystack key. Keep the original catalog for historical reconciliation.

Before reopening new checkouts, check both
`https://api.hookstride.com/control/v2/billing/catalog/` and
`https://hookstride.com/api/public-billing-catalog`. Expect schema 2, USD list
prices and GHS settlement. Confirm the same values via the authenticated
owner GET on the project's billing/usd-quote endpoint and verify live mode.

| New offer | USD | Credits |
| --- | ---: | ---: |
| Flex | 5.00 | 25,000 |
| Flex | 12.50 | 100,000 |
| Flex | 24.50 | 250,000 |
| Flex | 62.00 | 1,000,000 |
| Team, 30 days | 35.00 | 250,000 |

Verify the Free quota against the deployed allowance separately. This switch
does not change Free grants, existing Team periods or negotiated contracts.
On mismatch keep new checkout paused, preserve callbacks and verification,
and restore the previous snapshot-aware configuration.
