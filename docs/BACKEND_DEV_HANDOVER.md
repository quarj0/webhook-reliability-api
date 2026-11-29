# Hookstride backend handover, 2026-11-29 UTC

## Verified branch and merges

`backend-dev` was fetched at `cc2eeffbdfcd56a61c07cdd4368131a460611557`. Read `AGENTS.md` before working. The first-parent history confirms #211, #296, #308, #340, #344, #350, #355, #360–374, #379, #380 and #382. The existing provider-signed inbound routing, shared allowances, workspace grants, recovery and local CLI forwarding are the starting point.

| PR | Reviewed head | Merge commit | Verified evidence |
| --- | --- | --- | --- |
| [#384](https://github.com/quarj0/webhook-reliability-api/pull/384) | `a7f698cd4a25c51d1c623475973704211c361e37` | `84a1059f990d19e7bea370af8de3c05ef084f053` | Django CI and integration passed. |
| [#354](https://github.com/quarj0/webhook-reliability-api/pull/354) | `4bd501cd3d210b09e9429ca2a8ea46fb909728c7` | `157e7c8173e17a9d107a5d4a367738bc2d867d59` | CI passed. Both staging Compose files rendered 0/1 correctly for API, worker and beat. Local forwarding, schema and deployment tests passed with 36 tests and 30 subtests. |
| [#387](https://github.com/quarj0/webhook-reliability-api/pull/387) | `1318c8f29453cf213c27deefe9d156a65f9fc80b` | `cc2eeffbdfcd56a61c07cdd4368131a460611557` | CI and shell syntax passed. |

Combined `backend-dev` Go reliability [46250870673](https://github.com/quarj0/webhook-reliability-api/actions/runs/46250870673) passed. API, Docker and the normal Coolify staging workflow passed in [46250870651](https://github.com/quarj0/webhook-reliability-api/actions/runs/46250870651). Remote staging forwarding remains unverified without a disposable staging source and development token. Go-managed source forwarding still lacks the Django forwarding queue integration. The existing #298 is an older draft with extensive frontend changes, so it was left for its release owner.

## Recovery and notifications

[#388](https://github.com/quarj0/webhook-reliability-api/pull/388) head `7269b412f7a4c3b5a2e166dd1bc674257de476a2` sequences the existing recovery alert migration after the existing alert primary-key migration. No migration drift. Python 3.14.6 Ruff and 18 alert tests passed. Exact-head Codex review completed cleanly. Both prior threads were resolved after checking the fixes and running the PostgreSQL tests.

Exact-head Django CI [46250797372](https://github.com/quarj0/webhook-reliability-api/actions/runs/46250797372) and cross-stack [46250797376](https://github.com/quarj0/webhook-reliability-api/actions/runs/46250797376) passed. Go reliability [46250797386](https://github.com/quarj0/webhook-reliability-api/actions/runs/46250797386) failed twice in the unchanged seven-project gate. The second attempt missed 439 of 4,160 scheduled offers at the bounded generator, with all submitted requests accepted. A third attempt was requested. The same exact head passed both open-loop checks locally, the recovery feed scoped rollback and gap tests, process-kill reconciliation, PostgreSQL hard-stop crash recovery, lease recovery, circuit fencing, inbound validation, proxy outage recovery and the 512-event extended-outage test. That test reconciled 512 units and 521 attempts after nine failures while a separate project delivered. Review and check the exact current head before merging.

Go terminal-failure email remains a gap. Django queues terminal-failure mail from its own event model. The new Go feed captures circuit transitions and feeds a default-disabled recovery alert preference and outbox. A later integration needs a fenced terminal event identifier and durable Go-to-Django reconciliation with the existing verified-owner failure preference and provider idempotency. The recovery and terminal categories have distinct eligibility. No live email was activated.

The destination health API contract is in `docs/GO_DESTINATION_RECOVERY_HEALTH.md`. The recovery alert API for the concurrent frontend branch is in `docs/GO_RECOVERY_NOTICE_FEED.md` on #388.

## Capacity and overlap

- [#375](https://github.com/quarj0/webhook-reliability-api/pull/375) head `71bf61ca637c8879a1d4135e6728f6dbe01255d3` is an ancestor of #376.
- [#386](https://github.com/quarj0/webhook-reliability-api/pull/386) head `b0d3279eface69fa61cfccb5f767400b530a2ac9` has separate commit identities. #376 carries the same bounded refill retry, short-context authoritative token call, PostgreSQL lock regression, and sustained gate. #376 also applies the deadline fix to its newer pipelined limiter.
- [#376](https://github.com/quarj0/webhook-reliability-api/pull/376) head `ad1263e1b38392d23abb39f64bf74bafeee030ba` is the integrated candidate. Keep its grouped quota fallback, crash and outage gates, and all streaming tools. All three PRs had completed clean reviews on the recorded heads. Their failure statuses remain relevant.
- Actual #376 Actions [46248894777](https://github.com/quarj0/webhook-reliability-api/actions/runs/46248894777) passed the 7 short, 7 sustained and 12-project gates, failed 17 and both 200-project gates. The baseline 200-project run had 6,891 of 6,907 writer-pool acquisitions wait, median batch size one, and rate-reservation p99 1,617.54 ms.
- [#393](https://github.com/quarj0/webhook-reliability-api/pull/393), `d25f0d8ca05e07ecb9f7cd7694786d168d9eb7dc`, adds a measured candidate experiment directly on #376. It partitions the same 12 connection budget into eight commit and four rate connections, logs per-project p99.9 and per-pool acquisition measurements, and preserves assertions.

Two-core isolated Cloud, PostgreSQL 17, Go 1.27.4 measurement:

| Gate | #376 accepted | #393 accepted | Offered |
| --- | ---: | ---: | ---: |
| Seven short | 4,160 | 4,160 | 4,160 |
| Seven sustained | 15,208 | 15,600 | 15,600 |
| Twelve | 8,160 | 8,160 | 8,160 |
| Seventeen | 12,160 | 12,160 | 12,160 |
| 200 baseline | 11,500 | 11,500 | 11,500 |
| 200 peak | 17,250 | 18,239 | 84,400 |

Peak missed 67,150 offers with the combined pool and 66,069 with the split pool. The split pool also saw 92 busy responses and higher worst-project p99 at 17 and 200 baseline. See `docs/GO_BATCHED_AUTHORIZATION.md` on #393 for latencies. The real streaming load command, signed receiver capture and both reconciliations passed the existing 13-event smoke. The 1%, 10% and 100% endurance stages remain pending dedicated sizing and access. No workload was sent to production or to customer endpoints.

Run paired gates on a dedicated host and separate the load generator when diagnosing misses. Inspect writer/limiter pool latency and single-event commit cost before choosing settings or changing the gate. Consolidate the verified result into #376, then retire #375 and #386 once all surviving changes and tests are accounted for. The 100% target remains 100,050,500 events.

## Paid workspace escrow

[#392](https://github.com/quarj0/webhook-reliability-api/pull/392) base `cc2eeffbdfcd56a61c07cdd4368131a460611557`. Implementation `51e8bd3e765c04c4b6f775307e3fdc7df33fd098` uses the existing workspace lock and atomic Go metering, immutable allocation UUID and epoch, scoped binding, terminal seal/tombstone, and idempotent closed usage settlement. Follow-up `f9f9360ef9fba5c647dfbf636dcfc7ccb59b9f91` adds Paystack Team renewal and pending Flex refund regressions. No live provisioner or scheduled caller. Existing pilot restrictions apply.

Real separate PostgreSQL databases passed 27 escrow, usage and refund tests. Coverage includes concurrent Django spending and reservation, actual Go durable accepts, a rejected exhausted grant, stale provisioning, tenant scope, archived sibling usage, crashes on either side of the database boundary and duplicate settlement. Full Python suite on the implementation revision passed 677 tests and 215 subtests with 20 skips. Follow-up Team and refund suites passed 28 tests. Migration drift, Ruff, Django system checks and strict schema passed. API usage fields are documented in `docs/GO_WORKSPACE_BILLING_MIGRATION.md` on #392 for the frontend owner.

Before activation, implement durable runtime ownership with ingress fencing and rollback, versioned multi-project configuration, a bounded delivery scheduler, active grant balance reconciliation, grant rollover within a month, a path to seal refunded allocations, and erasure reconciliation. Exercise all of these on hosted isolated development with Team/Flex purchases, refunds and renewals across runtimes. Do not activate billing or production notifications while these remain open.
