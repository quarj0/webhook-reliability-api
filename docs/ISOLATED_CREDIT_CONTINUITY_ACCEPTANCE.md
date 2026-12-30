# Isolated credit-continuity acceptance (not a rollout authorization)

Run on a disposable **private** dev clone of the exact reviewed Go/Django and
frontend-dev revisions. Pin the SDK/CLI source commits; build only local test
artifacts. Use a fresh isolated PostgreSQL database, disposable receiver,
synthetic signing keys, and an in-memory mail capture. Allow only loopback /
fixture-network traffic. Do not use a customer account, a production backup,
Paystack/Resend credentials, a real top-up, or publish packages. Do not change
the shared dev or production admission contract, flags, or billing records.
The fixture must stop rather than run if its target/database are not disposable.

1. Create synthetic owners, workspaces and projects under two different plans
   with exact-scoped project credentials. Verify unauthenticated and
   cross-workspace history/detail access fails. Leave normal Testing mode
   independent. Start with the global default contract at 0 and assert no
   exhausted traffic is held.
2. In the private clone only, verify healthy compatible sweep and captured
   owner-notice worker, then set the clone's global contract version to 1.
   An exhausted old v2 client with no negotiation still gets retryable 429
   and no row, debit or receiver request. The new SDK/CLI sends exactly one
   X-Hookstride-Accept-Held-Events: 1 header and a stable Idempotency-Key.
   Both plan fixtures receive 202 with the same hold semantics. A repeated key
   and unchanged data return the same 200 receipt; conflicting data return
   409. Already funded work still retries normally at a zero balance.
3. Verify signed native ingress accepts held traffic via its provider
   contract, no SDK header, no extra charge per destination. Test HTTP and
   polling fanout, including unchanged ordering/positions for funded items.
   Race identical requests near a small fixture-wide cap. Over-cap response
   must include 429/Retry-After and have no partial acceptance.
4. In the real dashboard through the existing signed-in host boundary, open
   a mixed history snapshot. Check held label and its UTC deadline, no
   receiver attempt or Replay action. Verify DLQ, funded totals, success
   rate and retry throughput do not count held/expired rows. Confirm single
   and bulk replay are not offered and scoped backend rejects those receipts.
5. Replenish one fixture via the existing billing test grant, not a payment.
   Check exact-once debit, normal outbox/stream publication, original event
   IDs/bytes, and successful receiver proof. Leave another holder to expire
   with a bounded fixture-only short deadline. Check expired receipt still
   resolves, payload absent, no attempt or charge, no replay, and one bounded
   owner notice captured. Replenishing afterwards cannot revive expiration.
6. Return the fixture-wide contract to 0 while keeping reconciliation on;
   verify no new holds even from negotiated clients and existing receipts
   continue to drain. Record versions, counts, state transitions, receipt IDs
   and receiver assertions without storing signing secrets or bodies in the
   report. Dispose only the fixture resources.

Passing this run does not enable shared environments. The v2-only SDK draft
must remain separate from negotiated 202 changes; no SDK publish until
production v2, acceptance above, and the shipping decision are confirmed.
