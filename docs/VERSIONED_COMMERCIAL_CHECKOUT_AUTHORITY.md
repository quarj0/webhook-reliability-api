# Versioned commercial checkout authority (dormant, backend draft)

This is a separate future-catalog slice. It does not publish a price book,
charge a card, create a gateway session, edit deployed configuration, or
replace historical/current prices. Applying the additive schema creates **no
approved offer rows**. The only customer endpoints review and consent to an
approved fixed one-time offer; they return `payment_available: false` and
produce neither a charge record nor a payment link. The stateless advisory
capacity quote and current prepaid payment-intent changes are separate.

## Authority and invariants

- An immutable offer identifies a revision, existing plan/grant shape,
  effective interval, independent commercial approval reference and consent
  version. PostgreSQL forbids updating or deleting approved offer evidence.
  The selector chooses the newest effective version first and fails closed
  if it expires or is invalid; this does not resurrect an older version.
  No API publishes offers. The approval reference never leaves the server.
- The exact active workspace owner/project must mint and review an offer
  quote. Testing and projects outside a bound SAML workspace cannot enter
  the contract. Consent names the immutable terms digest, visible amount,
  currency and version, with affirmative one-time acceptance. An old,
  superseded, revoked or expired quote cannot enter checkout. Duplicate
  consent is a no-op and no billable state arises. A draft consent can be
  withdrawn before authority is reserved.
- An internal, unexposed reservation adapter locks the existing workspace
  authority and binds one quote to one existing `BillingRecord` using the
  existing prepaid grant and renewal fences. No provider call happens in
  this adapter. Snapshot terms and the tracked provider integration are
  pinned. The ownership/race barrier and immutable evidence guards are
  not optional plan policies.
- The existing signed callbacks and separately fetched Paystack verification
  remain authoritative. Only the exact reference, amount/currency, original
  quote/record evidence, integration and provider-verified payment time
  inside the quote window can grant. A late or unverifiable payment is not
  treated as a successful purchase; it requires reconciliation/refund
  review. Refunds use the existing verified refund ledger and charge linkage,
  including for paid-but-not-granted records. Duplicate callbacks/refunds
  do not create a second grant or refund entry.
- Existing purchases still settle and refund through the same historical
  terms, unchanged; later active catalog versions cannot rewrite a charge
  reserved under an earlier approved quote. A keyed provider fingerprint
  binds these new records to the configured integration without storing a key.
  Provider relocation or credential rotation needs confirmed reconciliation
  if it invalidates that proof; do not silently migrate old pending charges.

## Deliberate gates before any payment link

Keep commercial tables empty until authorized effective prices and offer
terms exist. This slice is purposely limited to fixed one-time, same-currency
Team/Flex grant shapes supported by the existing ledger; no inferred taxes,
conversion, subscription mandate, deferred debit or Enterprise promises.
A payable rollout must prove the provider's order/session expiry and behavior
on late payment, exact current owner confirmation, credential recovery, and
clock behavior through signed settlement in an approved disposable sandbox.
If the gateway cannot enforce quote expiration at payment time, a lawful
late-payment/refund handling workflow has to be approved before issuance.

Current checkout integration is separate: before exposing any initialization,
compose the workspace unresolved-payments/idempotency guard, reference syntax,
and independent migrations with the reviewed current prepaid intent work.
Approve final prices, policy version/record retention, taxes and FX separately.
Metered/automatic authority requires separately legal approved, explicitly
revocable consent, pricing bounds, atomic hard spend caps, a supported provider
mandate and tests covering late money, revocation and refunds. Nothing in this
draft claims those approvals or implicitly opts in an account.

## Session authority at the transaction boundary

Quote issue, detail, confirmation, withdrawal and dormant charge reservation revalidate the exact persisted Control session while holding the current active actor, workspace and owner membership. Expiry, revocation, changed credential family or lost MFA/SAML binding fail closed before writing consent or authorization. A session bound to another workspace cannot borrow the actor's ownership there. No provider work occurs under these locks.
