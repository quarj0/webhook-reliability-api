# Custom checkout on DEV

The existing USD sandbox checkout accepts a Custom configuration or an approved offer ID.
Owners review a fresh, server-calculated GHS amount before confirming. Estimates and
support requests alone never grant access. The provider must verify the reserved
reference, currency and amount. No recurring authorization is requested.

The $100 base includes one million events, ten projects and any whole number of
retention days from 7 to 90. Longer retention is priced in 30-day steps up to 360.
Extra projects and event units are priced separately. Delivery capacity above
the default requires commercial review. The calculator is not a throughput guarantee.

An operator can use approve_custom_offer to publish independently agreed terms for a
single project in the DEV sandbox. The approval reference must be opaque. This command
does not charge the user or activate a contract. Offers expire after seven days.
Only one quote can reserve an offer. An unconfirmed provider result needs reconciliation
before a new purchase. Check the payment record before issuing replacement terms.

Activation uses the existing 30-day Team funding ledger plus an approved Custom
contract for the same window. History displays Custom. Existing paid subscriptions,
active agreements, unresolved payments and renewal instructions block a conflicting
purchase. No existing credits are migrated. Unused full refunds revoke the associated
contract when the funding reversal is safe. Partial, spent and disputed grants
continue through manual review.

Apply billing migration 0013 after 0012. Existing quotes have null Custom terms.
Deploy the API before the dashboard. For rollback stop new checkouts, reconcile
all pending references, and retain the schema and settlement handler for already
reserved purchases. Reversing the migration drops the offer evidence and is
only suitable for an empty disposable database.
