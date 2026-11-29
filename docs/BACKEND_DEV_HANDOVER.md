# Hookstride backend handover, 2026-11-29 UTC

## Verified branch and merges

`backend-dev` was fetched at `c7b52ff41d40d8be948ad0b70f274718f8f6c4d6`. Read `AGENTS.md` before working. The first-parent history confirms #211, #296, #308, #340, #344, #350, #355, #360–374, #379, #380 and #382. The existing provider-signed inbound routing, shared allowances, workspace grants, recovery and local CLI forwarding are the starting point.

| PR | Reviewed head | Merge commit | Verified evidence |
| --- | --- | --- | --- |
| [#384](https://github.com/quarj0/webhook-reliability-api/pull/384) | `a7f698cd4a25c51d1c623475973704211c361e37` | `84a1059f990d19e7bea370af8de3c05ef084f053` | Django CI and integration passed. |
| [#354](https://github.com/quarj0/webhook-reliability-api/pull/354) | `4bd501cd3d210b09e9429ca2a8ea46fb909728c7` | `157e7c8173e17a9d107a5d4a367738bc2d867d59` | CI passed. Both staging Compose files rendered 0/1 correctly for API, worker and beat. Local forwarding, schema and deployment tests passed with 36 tests and 30 subtests. |
| [#387](https://github.com/quarj0/webhook-reliability-api/pull/387) | `1318c8f29453cf213c27deefe9d156a65f9fc80b` | `cc2eeffbdfcd56a61c07cdd4368131a460611557` | CI and shell syntax passed. |
| [#388](https://github.com/quarj0/webhook-reliability-api/pull/388) | `7269b412f7a4c3b5a2e166dd1bc674257de476a2` | `65b882132784c07b7bec7e686e5592c615084a8e` | CI, cross-stack and Go reliability passed. |
| [#392](https://github.com/quarj0/webhook-reliability-api/pull/392) | `f9f9360ef9fba5c647dfbf636dcfc7ccb59b9f91` | `c7b52ff41d40d8be948ad0b70f274718f8f6c4d6` | Exact Django CI and Codex review passed. Disposable cross-database integration passed. |

Combined `backend-dev` Go reliability [46250870673](https://github.com/quarj0/webhook-reliability-api/actions/runs/46250870673) passed. API, Docker and the normal Coolify staging workflow passed in [46250870651](https://github.com/quarj0/webhook-reliability-api/actions/runs/46250870651). The independent PostgreSQL forwarding suite passed 40 tests and 30 subtests, including the real CLI signature and acknowledgement flow. The later `backend-dev` head `c7b52ff` passed Go reliability [46258289257](https://github.com/quarj0/webhook-reliability-api/actions/runs/46258289257) and cross-stack [46258289250](https://github.com/quarj0/webhook-reliability-api/actions/runs/46258289250). Remote staging forwarding remains unverified without a disposable staging source and development token. Go-managed source forwarding still lacks the Django forwarding queue integration. The existing #298 is an older draft with extensive frontend changes, so it was left for its release owner.

## Recovery and notifications

[#388](https://github.com/quarj0/webhook-reliability-api/pull/388) head `7269b412f7a4c3b5a2e166dd1bc674257de476a2` sequences the existing recovery alert migration after the existing alert primary-key migration. No migration drift. Python 3.14.6 Ruff and 18 alert tests passed. Exact-head Codex review completed cleanly. Both prior threads were resolved after checking the fixes and running the PostgreSQL tests.

Exact-head Django CI [46250797372](https://github.com/quarj0/webhook-reliability-api/actions/runs/46250797372) and cross-stack [46250797376](https://github.com/quarj0/webhook-reliability-api/actions/runs/46250797376) passed. Go reliability [46250797386](https://github.com/quarj0/webhook-reliability-api/actions/runs/46250797386) failed twice in the unchanged seven-project gate. The second attempt missed 439 of 4,160 scheduled offers at the bounded generator, with all submitted requests accepted. Attempt three passed and the PR merged. The same exact head passed both open-loop checks locally, the recovery feed scoped rollback and gap tests, process-kill reconciliation, PostgreSQL hard-stop crash recovery, lease recovery, circuit fencing, inbound validation, proxy outage recovery and the 512-event extended-outage test. That test reconciled 512 units and 521 attempts after nine failures while a separate project delivered. The exact reviewed and verified head was used for the merge.

[#395](https://github.com/quarj0/webhook-reliability-api/pull/395) fills the separate Go terminal-failure email gap. Implementation `d861c3cebd776e52ef36c5b9736e3c7cd2c230eb` publishes the terminal event UUID under the existing lease fence and reconciles it into the existing Django owner outbox. `3d42206c909efe6a939401f7693dff0a70dc00a5` corrects a review finding by passing the flag to both Go worker variants. That head has a clean Codex review. The full Python suite passed 687 tests and 215 subtests, 20 alert tests passed with fake email, and Go race and real PostgreSQL notice tests passed. Both Django notification overlays render disabled by default and the Go worker mapping was verified for 0 and 1. Exact-head GitHub CI [46259131911](https://github.com/quarj0/webhook-reliability-api/actions/runs/46259131911) was queued when last checked. No live email was activated.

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

Per-project p50, p95, p99, p99.9 and offer outcomes are in `docs/evidence/backend-capacity-2026-11-29.csv`. The original fixture did not emit p99.9, so that column is empty for the combined pool.

Peak missed 67,150 offers with the combined pool and 66,069 with the split pool. The split pool also saw 92 busy responses and higher worst-project p99 at 17 and 200 baseline. See `docs/GO_BATCHED_AUTHORIZATION.md` on #393 for latencies. The real streaming load command, signed receiver capture and both reconciliations passed the existing 13-event smoke plus a 200-project, 1,200-event disposable smoke. The latter accepted all events in 13.91 seconds and drained them with eight test workers in 1.59 seconds. The owner confirmed that both existing runners share the production VPS, and there is no dedicated VPS. Keep full endurance off that machine. The isolated sizing run accepted and reconciled 50,100 events from 200 projects. Intake took 100.11 seconds and signed delivery took 62.22 seconds. PostgreSQL grew from 8,656,563 to 123,778,739 bytes. End-of-run WAL was 285,212,672 bytes and both journals totaled 14,999,040 bytes. The 1% stage projects roughly 2.3 GB of database growth and 0.3 GB of journals before WAL, container layers and disk headroom. The Cloud workspace had roughly 4 GiB free after local builds. The 1%, 10% and 100% stages remain unverified.

No workload was sent to production or to customer endpoints.

Run paired gates on a dedicated host and separate the load generator when diagnosing misses. Inspect writer/limiter pool latency and single-event commit cost before choosing settings or changing the gate. Consolidate the verified result into #376, The overlapping #375 and #386 were closed after verifying their surviving implementation and regressions in #376. Their branches remain available. The 100% target remains 100,050,500 events.

`feature/go-capacity-current-base` at `0dbd89ebff1341319ad5edcfd3669a9b54d18651` resolves the #376/#393 conflicts against merged escrow and recovery. It retains signed capture, strict gates, the recovery-notice test and both sets of CI branch entries. Re-running the integrated revision on disposable PostgreSQL passed the short and sustained seven-project, twelve-, seventeen- and 200-project baseline gates. The peak failed with 19,069/84,400 accepted, 64,860 generator misses, 471 busy, 0 throttled and 0 other errors. Go vet, race checks, signed soak smoke, partial workspace-grant fallback, recovery notice, and 512-event extended-outage tests passed. Review the integrated branch before carrying it back to #376. Its remote branch is outside the self-hosted stress allowlist.

## Paid workspace escrow

[#392](https://github.com/quarj0/webhook-reliability-api/pull/392) base `cc2eeffbdfcd56a61c07cdd4368131a460611557`. Implementation `51e8bd3e765c04c4b6f775307e3fdc7df33fd098` uses the existing workspace lock and atomic Go metering, immutable allocation UUID and epoch, scoped binding, terminal seal/tombstone, and idempotent closed usage settlement. Follow-up `f9f9360ef9fba5c647dfbf636dcfc7ccb59b9f91` adds Paystack Team renewal and pending Flex refund regressions. No live provisioner or scheduled caller. Existing pilot restrictions apply.

Real separate PostgreSQL databases passed 27 escrow, usage and refund tests. Coverage includes concurrent Django spending and reservation, actual Go durable accepts, a rejected exhausted grant, stale provisioning, tenant scope, archived sibling usage, crashes on either side of the database boundary and duplicate settlement. Full Python suite on the implementation revision passed 677 tests and 215 subtests with 20 skips. Follow-up Team and refund suites passed 28 tests. Migration drift, Ruff, Django system checks and strict schema passed. API usage fields are documented in `docs/GO_WORKSPACE_BILLING_MIGRATION.md` on #392 for the frontend owner.

[#396](https://github.com/quarj0/webhook-reliability-api/pull/396) adds explicit multi-project scope, per-project config transactions and generations, and a scheduler sharing one worker pool, database pool, receiver transport and retention loop. Initial commit `9e9decf98f342638f6b3e1c3c98710eda52323c3` and review fix `7d7398620b4268234d7733b9be669ef6fd9f9318`. The fix preserves eligible project startup and sync when other selected projects are missing or ineligible. Exact-head Codex review completed cleanly. GitHub CI [46259512659](https://github.com/quarj0/webhook-reliability-api/actions/runs/46259512659) and cross-stack [46259512647](https://github.com/quarj0/webhook-reliability-api/actions/runs/46259512647) were queued when last checked. All 16 real PostgreSQL/Go sync tests, signed worker rotation, Go vet and race checks, both Compose renders, and the existing 512-event outage fixture passed.

Before activation, implement durable runtime ownership with ingress fencing and rollback, active grant balance reconciliation, grant rollover within a month, a path to seal refunded allocations, and erasure reconciliation. Exercise all of these on hosted isolated development with Team/Flex purchases, refunds and renewals across runtimes. Do not activate billing or production notifications while these remain open.
