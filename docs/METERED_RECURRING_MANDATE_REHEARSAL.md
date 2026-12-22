# Metered and recurring mandate rehearsal (not payable)

This isolated backend draft has **no** checkout, webhook, payment provider,
ledger, quota-admission, scheduling or customer API hook. Its PostgreSQL
tables start empty. It does not modify existing Paystack renewal, available
credit, grants, refund handling or the separate fixed one-time commercial
authority. Sample terms only exist in tests. A feature switch is not consent
to a payment.

The service rehearses exact owner/project-scoped consent to immutable
approved terms and legal version. The receipt binds currency and period,
rate revision (metered) or exact amount and cycle (recurring), and an
affirmative spending ceiling. Plan membership, old payment-card approval,
and approval on another project are not permission to pay.

The workspace lock makes the simulation maximum atomic across its projects
and both purposes. New consent cannot reset the same-window maximum; lower
consent limits remain effective. Stable request identities survive
cancellation and window rollover and cannot spend simulator budget twice.
Recurring uses one scenario per existing paid Team cycle even if a consent
is replaced. Withdrawals cancel only these unexportable rows. No simulated
work affects credits, refunds or the payment ledger.

## Gates before any financial authorization

- Approve the actual prices and legal wording, FX/taxes, metering input/rate
  calculation, rounding, period, reset/reduction rules, and debt, notice,
  late-payment and refund treatment. The same-currency UTC-month cap model
  here is a rehearsal assumption, not commercial policy.
- Bind distinct consent and a reusable Paystack mandate to the exact verified
  payer. No assumed reusable Mobile Money authorization or reuse of existing
  fixed-price consent for different prices. Integrate only with the existing
  renewal scheduler and BillingRecord, refunds and entitlement ledgers.
- Model durable export/unknown payments before building any provider adapter.
  Cancellation can release only proven unsent exposure. Late verified money
  needs its original consent, reference, amount and currency or a reviewed
  refund route. Refunds must not silently refill a real cap or trigger a
  recharge. Prove expiry, late settlement, revocation and refund at the
  actual provider in an authorized sandbox before any real activation.
- Reconcile migration leaves across the independently reviewed billing slices
  before integration. Never apply rehearsal cancellation rules to past
  purchases or funded webhook delivery.
