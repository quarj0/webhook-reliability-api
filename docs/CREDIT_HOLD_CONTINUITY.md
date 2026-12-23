# Existing prepaid billing: durable credit-exhaustion continuity

This is outage protection, not a new paid feature or a new price catalog.
It applies to all commissioned Go **Production-mode** workspaces regardless of
plan, using the current already-funded quota and prepaid Flex credit authority.
Testing/simulation quotas remain separate. The old Django data plane must not
accept buffered v2 traffic, and no new monetary charge or automatic top-up is
introduced.

## API semantics

Outbound callers advertise the additive response contract with
`X-Hookstride-Accept-Held-Events: 1` on single and fanout sends. This is producer
protocol negotiation, not a workspace or plan entitlement. Existing SDKs that
accept only HTTP 200/201 are not silently upgraded: without this exact single
header, an exhausted new request preserves the previous retryable HTTP 429
non-acceptance, with no hold or debit. Updated SDKs should opt in automatically
and surface 202 as a new durably accepted hold rather than a delivery error.
Signed inbound provider callbacks use their authenticated native contract
without requiring a sender configuration header. Their retries still deduplicate.

- Normal funded admission and normal receiver retries are unchanged. An already
  charged event keeps its delivery job and retries even if the balance is zero.
- After an authentic and otherwise valid new event fails the current **workspace
  escrow** budget, the runtime may commit a bounded durable hold. The response
  is HTTP 202, not an ordinary queued-delivery success. Each outbound event
  returns its stable `id`, `status: "held_for_credits"`, and the UTC
  `credit_hold_expires_at`. The project event detail/list expose those fields.
  Signed ingress returns its existing source receipt ID, routed count, hold
  status and expiration. A fanout/batch preserves its original atomic unit
  semantics: outgoing per destination, incoming once per new provider message.
- Same-scope same-fingerprint idempotent retries return the existing receipt
  (HTTP 200), never a second charge or held copy. Conflicting data still returns
  409. Use an Idempotency-Key for outbound retry safety; unkeyed requests do not
  become magically idempotent. Provider-required exact acknowledgement bodies
  (Dropbox Sign) remain compatible, with hold state, receipt and expiry in
  X-Hookstride response headers.
- New funded credits make ready holds eligible for atomic release. The current
  grant trigger charges their exact original unit count once; the transaction
  creates HTTP outbox jobs and/or publishes polling items with the original
  event IDs and already transformed payloads. New traffic does not consume
  credits reserved for previously ready holds. A paused/revoked/stale route
  does not block unrelated funded traffic. Source activation and project scope
  are rechecked before release; routing is not recomputed.
- If the buffer cannot accept the entire request, the service returns HTTP 429
  `CREDIT_HOLD_BUFFER_FULL` with Retry-After and no new receipt or event. A
  stale or uncommissioned accounting/runtime authority does not return 202.
  When the hold-only writer lane or its short capacity lock budget is busy,
  the service returns HTTP 429 `CREDIT_HOLD_BUSY` and `Retry-After: 1`. The
  event was not accepted; retry it with the same Idempotency-Key. Ordinary
  quota rejection remains when a safe hold or compatible response is unavailable.
- At the immutable deadline an unfunded item cannot be charged or dispatched.
  Its state becomes `expired_for_credits`, payload is scrubbed, and a compact
  receipt preserves exact deduplication and expiry metadata. It is not replayable.
  The owner gets a bounded aggregate billing notification, with no payload or
  charge. A later top-up never auto-releases an expired item; re-submission,
  when appropriate, requires a new application event/key.
- Details redact logically expired payloads even before the next reconciliation
  sweep. Physical scrubbing and expiry notices are asynchronous; if workers are
  unavailable, the service stops accepting additional holds as its readiness
  lease expires, and retains existing bounded durable records until recovery.
  Funded delivery metrics exclude held/expired records; event stats include
  explicit `held_for_credits` and `expired_for_credits` counts.

## Bounds

Initial conservative service-protection ceilings: 24 hours, 1,000 held items and
16 MiB accounted storage per workspace (all projects combined), 100,000 items and
1 GiB storage across the Go target. Count fanout copies and canonical JSON
storage plus conservative metadata overhead; an incoming notification with
zero routes still consumes one item. Capacity can only be lowered or configured
within the database's checked hard ceilings after measured staging acceptance.
These are not free emergency delivery units, new prices, or per-plan benefits.
The global row is serialized **only for exhausted admission and hold transition**;
funded ordinary admissions retain the existing grant accounting, plus an indexed
workspace lookup for ready holds. A serving process allocates up to two
nonwaiting hold writers from its actual writer pool; PostgreSQL's short
reservation lock budget is only used by exhausted admission and does not
change funding, expiry, or ordinary funded intake lock timeouts. This bounds
hold contention but does not guarantee fairness under unbounded input.
Verify the deployed admission profile, both skewed and evenly distributed
load, funded tail/5xx, storage headroom, expiry scrub and notification backlog
before automatically recording a ready runtime. The hard ceilings alone are
not an accepted operating envelope.

## Safe deployment / rollback

1. Apply Django additive billing outbox migration and the additive Go schema using
   the existing pinned schema-owner maintenance process. No production data is
   modified by this code branch or its tests. The active Go API writer needs
   existing event/receipt insert/update and hold admission procedure execution;
   no delivery worker or public credential receives funding/expiry privileges.
   Verify actual runtime role privileges and the existing outbox/stream guards.
   Current SDK releases that recognize only 200/201 must be migrated to
   support 202 and held status before that commissioning. Do not advertise
   held behavior live until client compatibility is accepted.
2. Deploy the matching API, restricted delivery worker and pinned config-sync
   sweep plus the existing Django billing notification job. Only a recent
   compatible sweep plus a recent configured notification-worker heartbeat
   enables new holds after the operator records the verified API/UI/SDK
   contract version 1 in the global authority (default 0). A compatible worker
   never enables the new 202 contract itself. This is a temporary global
   commissioning receipt, not
   a workspace or plan toggle; there is no alternate admission path if it fails.
   Existing funded delivery health does not depend on the new sweep.
3. Verify actual PostgreSQL schema and role scope, current workspace credit
   exhaustion, 202 receipt persistence, competing duplicate/new requests,
   replenishment atomicity, signed inbound fanout and payload snapshots,
   expired payload cleanup and recorded owner notice. No real customer
   payloads, payment, or notification credentials are needed in test.
4. For rollback, stop **new** credit holds by clearing the global contract-version
   receipt and stopping/expiring the compatible admission lease. Keep the compatible sweep, schemas and notification outbox
   operating to fund or expire already acknowledged holds. Never drop data or
   switch to an older intake writer that mistakes holds for funded work.
   Verify active hold count zero, outbox and polling receipts reconciled,
   notification outbox transferred, and ordinary funded deliveries healthy
   before retiring the hold runtime. The schema is additive; dropping or
   rewriting it is not an ordinary rollback.

No held event can reserve a new ledger, generate a surprise payment, bypass a
signed ingress verification, or reset capacity by creating another project.

### Isolated admission pressure experiment

The public API applies bounded per-credential authentication and canonical per-project local concurrency protection by default. This is overload protection, not a plan restriction or a fixed per-project billing/request rate. An independently configured shared rate/writer profile retains its existing behavior.

`TestCreditHoldFundedIsolationLoad` is an opt-in, fresh disposable PostgreSQL laboratory fixture; it never targets a live URL. Set `HOOKSTRIDE_RUN_CREDIT_HOLD_PRESSURE=1`, `HOLD_PRESSURE_SKEW=1`, and `HOLD_PRESSURE_RECOVERY=1` and run only this test with the disposable loopback test database. For a comparison use a fresh database and `HOLD_PRESSURE_ADMISSION=unprotected`. The fixture measures all responses and accepted-response percentiles separately, records overload/retry status, checks every persisted hold and every funded debit/outbox against the acknowledgement counts, and checks recovery after pressure. No p99 promise is implied by a short local fixture.

With PostgreSQL fsync, synchronous_commit, and full_page_writes on in a local nine-CPU fixture, 24 exhausted and four funded projects (48 funded requests/s) were offered mixed requests including fanout. At 320 and 460 exhausted requests/s the unprotected first-pass acceptance of funded requests was 55/96 and 26/96. The bounded admission profile admitted 96/96 at both rates; all 24 exhausted projects recovered and the ledger reconciled. Saturated workspaces may legitimately return a retryable capacity denial with no receipt.

An independent, fixed-offered-rate canonical v2 intake experiment on the same class of fresh disposable database used 520 requests/s (five projects at 100/s, two at 10/s) for 30 seconds. Comparing bounded local admission budgets:

| Per-project / global active slots | Acknowledged / offered | First-pass retryable 503 | Highest observed project p99 |
| --- | ---: | ---: | ---: |
| 4 / 32 | 13,904 / 15,600 | 1,696 | 1,779 ms |
| 8 / 48 | 15,204 / 15,600 | 396 | 274 ms |
| 12 / 64 | 15,448 / 15,600 | 152 | 206 ms |

No accepted event was lost or duplicated and all acknowledged identities reconciled; however **none of these observed default-profile runs met a 100% first-pass admission gate at 520/s**. The 12/64 choice keeps work bounded with an unchanged 12-connection writer pool and no fixed request rate. It also admitted 96/96 funded requests during both exhausted-credit surge rates; funded p99 was 18.31 and 14.85 ms respectively. The same bounded profile admitted 96/96 quiet funded requests at every mixed surge rate with a separate entirely funded competing workload. The short runs, constrained WAL budget, and shared host are not production capacity or an SLA; storage checkpoints and concurrent pressure need longer intake and separate delivery tests on representative infrastructure. No live production configuration or deployment has changed.

### Stable-key eventual acceptance under HTTPS load

Run the explicit disposable-only experiment with `HOOKSTRIDE_STABLE_RETRY_HTTPS=1`, a loopback PostgreSQL test database named `hookstride_data_plane_test`, and `go test -run '^TestV2DefaultAdmissionStableRetryHTTPS$' -v -count=1` in `dataplane`. It uses the bounded 12/64 default, 12 writer and four reader connections, five 100/s and two 10/s project cohorts, verified HTTP/2 TLS at ingress, and a fixed 30-second first-offer schedule. A separate 16-worker bounded retry pipeline retries only explicit transient overload responses, honors Retry-After with bounded jitter/backoff, preserves the original body and idempotency key, and permits at most four retries. Recovered requests are submitted again at low rate to confirm the same ID, and all exact receipts, usage units, events and outbox entries reconcile. The fixture fails on missing or double-charged offers and reports first-pass and eventual metrics separately.

December 23 isolated durable PostgreSQL run (fsync, synchronous_commit and full_page_writes on): 15,552/15,600 first-pass accepts; all 48 retryable responses recovered on the next attempt, for 15,600/15,600 unique eventual accepts, zero exhausted retries, zero transport/store failures, and exactly 15,600 charged events, receipts and outbox entries. Both quiet cohorts accepted 300/300 on the first pass. Worst cohort eventual p99 was 154 ms; for the small recovered-only cohorts the maximum measured p99 was 2,123 ms, including backoff. Total experiment including duplicate confirmation was 30.59 seconds. The 48 retryables are a different observed sample from the earlier 152 first-pass retryables. No production SLO or throughput claim, and no live deployment, is implied.
