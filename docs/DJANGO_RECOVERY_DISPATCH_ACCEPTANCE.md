# Destination recovery alert dispatch: acceptance contract

This is an internal release gate, not customer documentation. The Django producer in #628 records receiver outcomes only; it is disabled and sends nothing. The current Go recovery worker reads one configured project's sequenced feed. Reusing that feed's cursor for Django notices is unsafe. Automatic dead-letter replay is a separate feature.

## Required before adding a consumer

- Persist an authoritative delivery runtime and generation for the effective routing scope in the same transactional system that fences lifecycle changes. A successful result must match both the active runtime generation and the current destination version. A rollout label, config flag, or a different row ID is not proof of exclusive ownership.
- Change ownership only after admission is fenced and in-flight workers from the previous generation are drained or guaranteed to have their late results rejected. Define recovery state across cutover explicitly: invalidate old unprocessed notices and start a fresh observation window unless transferring a canonical incident identity atomically.
- Use an explicit alert preference and the verified current owner, re-evaluated with the current entitlement at reservation and immediately before sending. Respect opt-out/re-enable as a new preference generation; never send old notices after re-enable. Preserve Free email-only rules and the existing distinction between failed-delivery and recovery capabilities; do not treat email-only as permission for recovery.
- Under control-plane transaction locks, reserve a unique logical alert for the owning runtime generation and incident transition, debit the allowance only once, and enqueue channel deliveries using the existing safe payload, signed-webhook path, and current channel revision. An ambiguous network outcome can still duplicate a provider send: use a stable per-channel delivery ID on retry and document that guarantee instead of claiming exactly-once delivery.
- Set explicit bounded notice retention; reconcile before eligible notice expiry and handle deletion of the source attempt/project without leaving dispatchable notices or orphaning persisted customer content. Do not log credentials, endpoint bodies or event payloads.

## Tests required

| Case | Required evidence |
| --- | --- |
| Default off | With normal defaults, complete real signed Django deliveries against a local receiver. No observation or recovery notification should be produced. |
| Positive path | With a locally commissioned Django owner and eligible opted-in test project, send two genuine receiver 503s and then a 2xx. Verify one unavailable and one recovered observation, one logical alert per enabled transition, a captured email and a captured custom webhook with a validated signature. Verify the message contains no source event payload or signing secret. |
| Runtime cutover | Hold a Django result and an alert reservation across the owner-generation fence, then let Go receive deliveries. Prove late old-generation work cannot reserve or emit competing alerts and that new-generation work can emit. Repeat in reverse and show the transition does not rely on timestamps alone. |
| Concurrent workers and ambiguous send | Reconcile the same notice concurrently with real PostgreSQL. Verify one quota debit/parent, one delivery row per channel and stable per-channel delivery IDs on network retry. Exercise pre-send crash and post-send lost response separately. |
| Eligibility and revocation | During a queued delivery, change owner, disable/re-enable the alert, downgrade, or rotate the channel. Stale work must not send; Free cannot receive recovery or bypass channel eligibility via this path. |
| Destination edit and expiry | Change URL, pause, or delete the destination while an old attempt finishes; also expire a retained observation or remove the project. No stale or orphaned notification can be dispatched. |

Until these pass on real PostgreSQL and isolated receivers, keep collection dormant and leave public availability unchanged.

## Durable poll progress (still private)

The reservation poll checkpoints only the current project and Django authority
generation, after considering a bounded batch. The existing observation producer
serializes notice inserts on that authority row. Retries can safely reconsider a
partially reserved batch; an old generation and slower concurrent polls cannot
overwrite current progress. The poll does not send notifications or advance the
Go feed. Do not schedule it until runtime ownership, drain, and bounded
project scheduling have been independently verified.
