# USD checkout candidate

This combined backend and frontend compatibility candidate does not activate USD pricing.
Default mode is legacy. Flex starts at $2.99 and adds $3.00 for each additional
bundle; Team is $16.99 for a 30-day period. Credit and quota values come from the
existing catalog and are not increased by this change. The server quotes one GHS
amount and never accepts a customer-supplied amount or exchange rate. The customer
must explicitly confirm the quote ID before Paystack initialization. Quotes and
snapshotted terms preserve the original amount, quota, bundle grant, expiry and
FX timestamp. The checkout does not create or change automatic renewal consent.

## Rollout order

1. Verify and deploy the snapshot-compatible migration and this additive quote
   migration. The existing production checkout remains in legacy mode.
2. Exercise the actual test lane on the canonical dev hostname with a verified
   Paystack test key, an isolated account/workspace, and no live cards or keys.
   Test one Flex bundle, a multi-bundle Flex purchase, and a separate Team pass.
   Verify prior GHS references, provider amount/currency, exact granted credit or
   paid period, repeated confirmation, callback/webhook replay, and refund flow.
3. Verify the paired customer UI explicitly shows the exact GHS
   amount and expiry before confirmation, and shows the required
   [Rates By Exchange Rate API](https://www.exchangerate-api.com) attribution.
   Keep raw rate data private. The public USD catalog is available only in the
   valid live lane and reports enforced allowances. Legacy pricing remains visible
   when the endpoint returns 404; ambiguous failures must not advertise paid prices.
   Verify browser confirmation, provider settlement and refund reconciliation in
   the isolated test lane before enabling production. The proposed higher allowances
   and any new automatic-renewal contract require a separately validated cutover.
4. Follow the linked [snapshot rollout and legacy ledger checks](./PRODUCTION_BILLING_SNAPSHOT_ROLLOUT.md).
   Pause checkout across all replicas and drain outstanding initializations.
   Verify the operator-reviewed preflight is green, including ambiguously
   abandoned or failed legacy references, and that no old writers remain. Test
   controlled egress to the fixed FX host without broadening receiver egress.
5. Only after steps 1–4 and the production deployment/rollback rehearsal,
   enable USD mode coherently on checkout writers. USD mode rejects the
   wrong Paystack key class or noncanonical origins. Both legacy write
   endpoints are fenced; signed callbacks and existing reference verification
   remain available. Smoke check public offers and the owner-only quote without
   initiating a real payment.

An uncertain Paystack response leaves its reservation pending, never automatically
re-initializes, and blocks new purchase reservations for that subscription until
reconciled. Do not clear or retry such rows blindly. Keep the additive columns and
do not roll back to a version that ignores reservation terms. Changing the
provider key with unresolved USD references requires explicit reconciliation
against the original integration; the new checkout will not reuse a quote or
verify through another key. Stop pricing cutover if any gate is incomplete.
