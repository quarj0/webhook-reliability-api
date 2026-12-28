# Versioned Flex and Team source authority (review only)

This is the separate paid-pending source contract, not a live pricing or grant
rollout. It is stacked on the verified Custom checkout foundation. The sibling
migration `0011_event_plan_checkout_authority` keeps an independent identity;
future integration with the Custom runtime migration chain requires a no-op join.

The exact existing signed USD pricing preview is recomputed server-side:
Flex 25k/$5, 100k/$12.50, 250k/$24.50, 1M/$62; Team 250k included/$35,
graduated prepaid capacity to 5M at $3 per 100k and 5–10M at $2 per 100k.
No extrapolation above the reviewed envelope. The approved policy must
independently bind the exact catalog revision, deployment-wide runtime
manifest, tax treatment, GHS settlement FX source and original integration.
No approving policy is seeded. Without actual versioned runtime readiness no
FX observation or provider initialization can occur.

Canonical project-scoped owner/MFA/SAML API:
- POST /control/v2/projects/{project_id}/billing/pricing-preview/
- POST /control/v2/projects/{project_id}/billing/event-plans/quote/ with signed preview_quote.
- POST /control/v2/projects/{project_id}/billing/event-plans/payment-intent/ with
  quote_id, exact terms_digest, terms_version, expected_amount_minor, currency=GHS,
  accepted=true, and stable Idempotency-Key.
- GET /control/v2/projects/{project_id}/billing/payment-intents/{intent_id}/
- GET /control/v2/projects/{project_id}/billing/event-plans/purchases/{purchase_id}/

The distinct whr-plan-v2- reference uses immutable version 2 purchase terms;
the old event-v1 record_plan/grant path cannot interpret it. A provider-verified
successful payment creates only exact pending funding. Neither subscription,
legacy grant or old lot is changed. Team's 30-day clock begins only in actual
authorized source/target activation; unused eligible Flex lots retain their
actual terms and do not inherit a periodic allowance. Pending/overdue and
refund-review receipts are explicit; no automatic renewal or surprise postpaid
overage. Old lots remain grandfathered. A processed refund creates an
immutable exact stop request and review requirement, not an inferred unused
credit refund.

Required dependent runtime work: distinct per-lot policy debit authority,
atomic no-double-spend selection between old event-v1 and new payload units
(across each accepted fanout and inbound notification), Team period activation
and settlement, hold/replay/retention/rate/project entitlements, restricted
publication/reader and durable reconciliation. The absent runtime module
fails closed. No real provider calls, paid activation, production or DEV merge
is authorized by this source review. All test data and FX/provider responses
are synthetic.
