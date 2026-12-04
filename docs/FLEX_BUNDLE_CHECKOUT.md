# Flex bundle checkout

Flex customers can buy multiple prepaid event-credit bundles in one payment.
Billing gives owners the current unit price, credits per bundle, and purchase
limit. The current maximum is 20 bundles per checkout. This change does not
alter catalog prices or credits per bundle in any environment.

Use `POST /control/v1/projects/{project_id}/billing/flex-checkout/` for a
quantity purchase. Keeping this separate from single-bundle checkout lets
older backend versions reject the request instead of charging the wrong amount.

A checkout request for multiple bundles supplies:

- `plan_code: "flex"` and `flex_bundles` (whole number).
- `expected_plan_amount_minor` and `expected_plan_currency` for the full charge.
- `expected_flex_credits` for the full grant.

The Control API calculates both totals from its catalog. A stale total or
changed credit grant rejects the checkout before it initializes Paystack.
Purchase terms are recorded before the single Paystack initialization and
used for settlement even if the catalog changes later. Credits are added
only after the provider confirms the exact reference, amount and currency.
Replaying a callback does not add credits again.

Older clients can still buy one bundle without sending quantity fields.
The web dashboard offers multiple bundles only after the backend reports
`flex_max_bundles_per_checkout`. Team and notification-credit checkout do
not accept Flex quantity fields.

Before release, use an isolated dev workspace with a verified Paystack
test-mode key. Select 10 bundles, verify the exact total, then confirm one
payment and one credit grant in Billing. Recheck the same reference and
confirm the balance does not increase again. Leave production unchanged
until the staged check and release review pass.
