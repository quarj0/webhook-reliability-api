# Confirm historical acceptance without admitting unsafe retries

The stricter materialization budget must not cause a producer to mistake an
already-accepted event for a new rejection. For an over-budget but otherwise
well-formed request:

- Outbound single/fanout requests with an exact idempotency key, canonical
  fingerprint and authorized project/write scope can read the existing
  acceptance receipt and return 200. A bound mTLS caller must revalidate its
  current certificate/token generation and cannot read the event payload.
- A signed inbound retry can confirm an exact source, project, external ID and
  fingerprint under the current source authority. An over-budget batch
  confirms only when every signed message has an existing matching receipt;
  a new or conflicting item does not create a partial batch.
- A missing historical receipt remains HTTP 400 (no new admission); an exact
  key with different data returns the standard conflict. Authorization failure
  and uncertain database reads retain their existing failure semantics.
- No code on this path reserves a receipt, charges quota, publishes an event,
  queues delivery or alters historical data. Returned event detail obeys the
  bounded historical readback rule, and write-only credentials receive only
  receipt metadata. Fingerprints and established canonical bytes are preserved.

The disposable PostgreSQL regression proves old single/fanout and signed
inbound/batch acceptance remains exactly-once under the new budget, new
requests are rejected, mismatched or foreign keys cannot claim the receipt,
and an authenticated real mTLS connection can confirm its historical receipt
without payload access but a wrong certificate or revoked binding cannot.
All 42 targeted tests passed. This is a review draft stacked on the stored
payload admission and historical readback guards; there is no live data repair,
deployment, frontend change or merge.
