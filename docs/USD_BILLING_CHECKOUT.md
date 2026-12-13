# USD prices and GHS settlement

Production checkout is unchanged. Flex starts at USD 2.99 for the first bundle and adds USD 3.00 for each additional bundle; Team is USD 16.99 per 30 days. Existing bundle, allowance, entitlement and billing periods are unchanged. Paystack continues to settle in GHS.

## Checkout contract

1. The backend is authoritative for USD prices and FX. Use a licensed server-side USD/GHS feed through narrowly scoped HTTPS egress. Accept only a finite, positive data point with provider timestamp and expected pair. Store the latest vetted rate, source, and observation timestamp. Reject stale or missing FX for new quotes; never accept a browser rate or silently fall back to a number hard-coded in the frontend.
2. New quote requests verify billing-owner authority and the selected plan and bundle count. Return fixed USD minor units and an exact GHS total, rounded once at the order level, plus a short-lived opaque quote identifier. Bind the quote to workspace, initiating owner, selected product and quantity, catalog version, rate observation and expiry. The UI shows the authoritative USD price and the precise GHS charge before the customer confirms.
3. Checkout locks and consumes the quote transactionally with the existing reserve operation. Verify owner, workspace, quote age, catalog validity and checkout intent. A stale or mismatched quote creates no payment and returns a replacement only for separate confirmation. Repeated submissions of the same valid quote return the same reserved checkout, not a new charge. An accepted quote keeps its GHS total even if a new market rate arrives before Paystack confirmation.
4. Preserve the new accepted quote as immutable payment terms: original USD amount, source rate/time, quoted amount and GHS settlement currency, product and entitlements. Verify Paystack amount and currency against those persisted terms; never recalculate an in-flight payment from the live catalog or rate. Display the settled GHS record and, when present, the accepted USD list price as distinct values. Reconciliation and refunds keep using original GHS settled amounts. No migration rewrites historical purchases.
5. Do not reuse prior renewal consent for price changes. Existing consent keeps its existing terms. For the new quote flow, a future renewal at a different GHS charge requires a separate confirmation unless a new, explicitly authorized variable-amount consent mechanism is built and verified. Existing Paystack credentials and settings are unaffected.

## Release gates

- Unit test exact cents and pesewas, one rounding per order, invalid quantities, malformed rates, staleness and expiry with a deterministic clock.
- Cover concurrent checkout and retries, expired and mismatched quotes, role changes, changes to the live rate after reservation, a wrong amount or currency from Paystack, and settlement/refund from persisted terms.
- In dev only, use verified Paystack test mode for Flex single/multi-bundle and Team. Compare the exact displayed GHS total, Paystack payment amount, recorded payment and resulting workspace entitlements. Confirm existing Team renewal authorization is preserved. No live payment or customer price changes until these checks pass.

## Sandbox API

- `GET /control/v1/projects/{project_id}/billing/usd-quote/` returns the USD catalog for an
  authenticated project owner without fetching a rate.
- `POST` to the same path with `{ "plan_code": "flex", "flex_bundles": 2 }` returns a private
  quote. Team needs only `plan_code`. Show `list_amount_minor` in USD and `amount_minor` in
  GHS before asking the customer to confirm. Show the provided attribution link with the
  label **Rates By Exchange Rate API**. The raw rate is neither returned nor logged.
- `POST /control/v1/projects/{project_id}/billing/usd-checkout/` with `{ "quote_id": "…" }`
  reserves a single provider reference. Reposting a quote returns the same issued
  authorization URL, never a second initialization. A 409 requires a fresh quote and
  confirmation; a 503 after reservation means check payment history before starting over.
- The dedicated endpoints require canonical staging and a Paystack test key. Legacy
  checkout endpoints, previously accepted payment terms, entitlements, and existing
  renewal settings are unchanged. This quote flow does not collect new auto-renew consent.
- Staging's HTTPS egress must allow the fixed `open.er-api.com` host without loosening
  restrictions on customer URLs. The server caches observations for one hour and rejects
  stale/malformed/unavailable rates. Do not publish new prices as purchasable until the
  frontend confirmation flow and canonical Paystack sandbox test both pass.
