# Provider-confirmed payment status

A reserved checkout is stored as unverified until matching Paystack evidence
establishes its status. Customer history may show Verifying, never Pending,
for an unconfirmed reservation. Only matching pending, ongoing, processing,
or queued responses establish Pending. Success settles entitlements once;
verified failed or abandoned charges grant nothing. A verified success that
cannot be settled safely remains under review. Refunds retain their separate
state and a late callback cannot credit a fully refunded payment.

The combined migration adds provider evidence and scheduling fields and marks
existing locally pending reservations unverified. The single bounded manual
reconciliation sweep and renewal verification continue to check unresolved
references. Account erasure is fenced by unverified and pending payments and
historical local failures without provider evidence. See
[AUTOMATIC_PAYMENT_RECONCILIATION.md](AUTOMATIC_PAYMENT_RECONCILIATION.md)
for the conservative recovery policy. A live Paystack sandbox rehearsal and
mixed-version deployment validation remain required before production.
