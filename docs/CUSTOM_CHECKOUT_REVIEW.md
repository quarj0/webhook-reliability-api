# Self-service Custom checkout (review-only)

This stack adds the same existing server-calculated USD Custom preview plus a
separate exact owner-confirmed settlement path. No new catalog is seeded; no
approved exchange-rate or tax policy is inferred. Production billing is not
enabled by this review.

Canonical v2 owner/MFA/SAML-scoped routes:
- POST /control/v2/projects/{project_id}/billing/pricing-preview/
- POST /control/v2/projects/{project_id}/billing/custom/quote/ with the signed
  preview token `preview_quote`.
- POST /control/v2/projects/{project_id}/billing/custom/payment-intent/ with
  quote_id, terms_digest, terms_version, expected_amount_minor (integer GHS
  minor units), currency=GHS and accepted=true; unique Idempotency-Key.
- GET /control/v2/projects/{project_id}/billing/payment-intents/{intent_id}/
  to reconcile the same reference without initialization again.
- GET /control/v2/projects/{project_id}/billing/custom/period/ to see current
  verified workspace-paid capacity.

A draft USD preview is never itself consent or authority to charge. A distinct
immutable deployment-wide CustomCheckoutPolicy must be approved for the exact
catalog revision, original integration identity, settlement currency, FX feed,
tax treatment, explicit terms version and independently verified runtime
manifest. No customer endpoint may create or update this record. A missing,
expired, revoked, mismatched or uncommissioned policy refuses payment, even
when its quote is mathematically valid. Approved GHS amount rounds once from the
aggregate USD minor-unit amount using the bounded fresh rate observation; no
unapproved surcharge or automatic FX fallback. `included_as_quoted` is a required
explicit commercial/tax approval, not a claim that Hookstride has approved a
particular jurisdiction's tax treatment. Do not create an approving record
before independent tax, currency, price and runtime verification.

The quote reserves no credits and the payment intent grants no credits. Only
an exact server-verified original provider payment within the accepted window
can create the immutable funded pending period and successful charge in one
transaction. No contract, paid duration, subscription change or grant is
created at payment verification. The receipt reads paid_pending_activation.
Existing Free intake remains intact until actual runtime preparation and a
durable transition request; abandoned or failed payment does not seal Free.
The internal runtime must prove exact target preparation, fence and reconcile
the existing grant, then commit one approved contract and immutable 30-day
start/end and activation digest. Neither customer-visible active status nor
target admission may be invented from a source payment alone. A 15-minute
internal activation-review threshold marks failure for reconciliation/refund
review; there is no automatic refund, recurring charge or unverified clock
restart. A processed refund revokes this exact authority and requires
reconciliation; it never guesses spent credits. Existing Team/Flex purchases
and written agreements retain their original terms. No automatic Custom renewal
or postpaid overage. The shared commercial transition guard protects existing
funded Team periods (including cancelled renewal), unused or ambiguous Flex
balances, unsupported subscription providers, and all unrelated manual
agreements across the workspace. An exact zero-balance Flex subscription and an
exact expired self-service Custom contract may be considered only when the
runtime can prove prior allocation reconciliation. Activation uses the same
guard while excluding only the authenticated pending purchase ID; it cannot
silently apply a different commercial rule after payment. A later purchase
requires prior exact period/grant settlement and no overlapping funding.

**Required independent runtime dependency:** the actual reviewed implementation
of apps.billing.custom_runtime.checkout_runtime_ready(project, policy, selection)
must validate persisted, independently verified, exact source/target and capacity
proofs, existing grant identity and safe handoff capability before
authorizing payment. The previously active Free grant is not sealed merely
because the customer begins checkout. The
missing implementation is deliberately false, not a feature toggle. The
CustomWorkspacePeriod record is immutable funding evidence; until the exact
runtime activation proves the transition, it is not a grant. It may never be
counted as a legacy calendar-month Free/Team/Flex balance. The separate runtime work must
use distinct paid-period allocations, exact credit units, immutable retained
period terms and effective delivery capacity, and prove refund/expiry
sealing without discarding funded delivery. No review on this stack alone
authorizes production or actual provider calls.

Test fixture policy and provider/runtime observations are synthetic. Hosted
PostgreSQL tests do not contact a real provider; the eventual commissioned
sandbox end-to-end and approved commercial policy remain release gates.
