# Provider-confirmed payment status

A checkout reservation is internal and unverified until Paystack returns a
validated transaction status. It is not shown as a pending payment in customer
history. Only matching provider pending/ongoing/processing/queued results set
pending. Success grants entitlement once; failed or abandoned payments grant
nothing. Refund status remains separate and is never overwritten by a late
charge callback. Historical pending rows are reverified because they may
have been local reservations.

A bounded periodic worker reconciles open references without issuing charges.
Provider outages leave an internal unverified state or the last confirmed
provider state; no fabricated success or failure. A definitive missing
reference/abandonment policy and live deployment verification remain release
gates. No production payment data is changed by this draft.
