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
can create the immutable period, approved contract and successful charge in
one transaction. A processed refund revokes this exact authority and requires
reconciliation; it never guesses spent credits. Existing Team/Flex purchases
and written agreements retain their original terms. No automatic Custom renewal
or postpaid overage. A later purchase requires prior exact period/grant
settlement and no overlapping funding.

**Required independent runtime dependency:** the actual reviewed implementation
of apps.billing.custom_runtime.checkout_runtime_ready(project, policy, selection)
must validate persisted, independently verified, exact source/target and capacity
proofs and previously sealed allocations before authorizing payment. The
missing implementation is deliberately false, not a feature toggle. The
CustomWorkspacePeriod record is the period authority and may never fall through
to a legacy calendar-month Free/Team/Flex ledger. The separate runtime work must
use distinct paid-period allocations, exact credit units, immutable retained
period terms and effective delivery capacity, and prove refund/expiry
sealing without discarding funded delivery. No review on this stack alone
authorizes production or actual provider calls.

Test fixture policy and provider/runtime observations are synthetic. Hosted
PostgreSQL tests do not contact a real provider; the eventual commissioned
sandbox end-to-end and approved commercial policy remain release gates.
