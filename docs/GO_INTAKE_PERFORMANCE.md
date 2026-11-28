# Go intake performance investigation

## Hosted baseline on November 28, 2026

Both runners executed backend-dev commit `cf3b8c7` with the same rootless PostgreSQL 17 fixture, synchronous commits, and loopback HTTP. Both outbound runs reconciled all 100,000 events across two projects with 48 clients, 12 writer connections and concurrent history reads. Neither inbound run produced a valid latency percentile.

| Runner | Accepted/s | Server p50 / p95 / p99, ms | HTTP p99, ms | Managed inbound |
| --- | ---: | --- | ---: | --- |
| contabo-hookstride-ci-01 | 880 | 39.88 / 115.91 / 246.68 | 257.61 | Timed out at eight minutes |
| hive-hookstride-ci-01 | 649 | 76.32 / 122.44 / 217.91 | 226.95 | Timed out at eight minutes |

The first benchmark overlapped the staging build. The retry ran on a different machine and also missed. Both fixtures excluded external receivers and public Internet routing. The inbound test's five-minute context previously covered setup and reconciliation. HTTP workers created independent requests and continued submitting until the outer test timeout. [Contabo run](https://github.com/quarj0/webhook-reliability-api/actions/runs/46152710244) · [Hive run](https://github.com/quarj0/webhook-reliability-api/actions/runs/46155013442)

## Controlled local observations

Each diagnostic used a fresh fixture database, a five-second submission window, identical request bodies and PostgreSQL 17 with pg_stat_statements, WAL timing and I/O timing. The local container reported two CPU equivalents and an 8 GiB memory limit. Each comparison below is one trial. Percentiles describe the measured scenario and include client waiting. The separate full gates retain their 100,000 events, original concurrency and 50 ms threshold.

- Managed inbound at eight clients and one tenant reconciled 6,301 events. The quota upsert accounted for 16.09 aggregate SQL seconds across concurrent transactions. Of the active-backend samples, 682 waited on transaction IDs and 129 on WAL sync. Transaction p99 was 23.28 ms, commit p99 was 3.29 ms, and pool acquisition p99 was 0.006 ms. The single-client, single-writer control had zero sampled transaction-ID waits and HTTP p99 of 2.29 ms.
- Outbound at two tenants had median non-singleton group size 13. Queue p99 was 15.86 ms, grouped transaction p99 was 16.95 ms, and pool acquisition p99 was 0.010 ms. At 50 tenants the small per-tenant queues produced individual transactions. Pool acquisition p99 rose to 54.76 ms and HTTP p99 to 77.46 ms.
- At 26,819 events, the pending-history query's EXPLAIN ANALYZE took 18.224 ms. Both the exact count and page retrieval scanned all event rows. The page used a top-N sort. Outbox lookups used the primary key. Removing concurrent history reads changed throughput from 5,359 to 6,067 events/s and p99 from 24.64 to 22.54 ms.
- The 500/s, 2,000/s and 5,000/s open-loop tests recorded scheduled-arrival p99 of 4.47, 30.33 and 226.16 ms respectively. All scheduled requests reconciled. At 5,000/s, measuring only the time from when a worker issued its request would hide queueing.

### Storage and synchronous commits

| Storage | synchronous_commit | Outbound events/s | Outbound p99, ms | Inbound events/s | Inbound p99, ms |
| --- | --- | ---: | ---: | ---: | ---: |
| Disk | on | 5,359 | 24.64 | 1,259 | 24.79 |
| Disk | off | 5,389 | 31.52 | 1,761 | 26.66 |
| tmpfs | on | 5,506 | 35.73 | 1,627 | 29.53 |
| tmpfs | off | 5,647 | 30.46 | 1,894 | 24.97 |

Synchronous commits and full-page writes remain enabled in the gate. The disposable experiment applied synchronous_commit per connection and destroyed its databases. Removing durable sync improved inbound throughput but did not consistently improve tail latency. The observed quota waits justify testing aggregate quota debits with atomic receipt, event and outbox writes. The connection pool results depend strongly on tenant count. The measurements give no basis for an HTTP framework change.

### Local diagnostic matrix

| Disk-backed trial, synchronous commit on | Accepted/s | HTTP p50 / p95 / p99 / p99.9, ms | Reconciled | Errors |
| --- | ---: | --- | ---: | ---: |
| outbound | 5,359 | 7.77 / 18.93 / 24.64 / 34.55 | 26,819 | 0 |
| one-client-one-writer | 1,320 | 0.71 / 1.00 / 1.75 / 4.14 | 6,601 | 0 |
| one-writer | 3,842 | 12.39 / 16.83 / 21.48 / 26.46 | 19,254 | 0 |
| no-history | 6,067 | 6.93 / 16.19 / 22.54 / 32.68 | 30,368 | 0 |
| open-500 | 500 | 1.48 / 2.25 / 4.47 / 21.34 | 2,500 | 0 |
| inbound | 1,259 | 5.01 / 15.79 / 24.79 / 44.92 | 6,301 | 0 |
| inbound-single | 787 | 1.21 / 1.66 / 2.29 / 5.61 | 3,933 | 0 |
| tenants-1 | 3,859 | 11.83 / 15.72 / 20.85 / 70.34 | 19,336 | 0 |
| tenants-10 | 3,732 | 10.56 / 30.75 / 38.39 / 60.20 | 18,685 | 0 |
| tenants-50 | 1,843 | 19.89 / 55.70 / 77.46 / 100.18 | 9,242 | 0 |
| clients-1 | 850 | 0.87 / 2.52 / 5.48 / 27.56 | 4,250 | 0 |
| clients-8 | 3,344 | 2.09 / 4.62 / 7.25 / 16.77 | 16,743 | 0 |
| clients-16 | 4,694 | 2.96 / 6.52 / 9.30 / 14.20 | 23,486 | 0 |
| clients-32 | 5,407 | 5.19 / 11.52 / 17.34 / 23.60 | 27,078 | 0 |
| clients-64 | 5,754 | 9.41 / 24.15 / 31.19 / 50.23 | 28,821 | 0 |
| clients-128 | 5,694 | 21.70 / 45.99 / 59.99 / 71.55 | 28,584 | 0 |
| writers-4 | 3,732 | 8.75 / 42.01 / 59.46 / 72.80 | 18,763 | 0 |
| writers-8 | 5,567 | 7.34 / 18.20 / 27.28 / 47.71 | 27,891 | 0 |
| writers-16 | 5,189 | 8.12 / 18.34 / 26.38 / 38.64 | 26,028 | 0 |
| writers-24 | 5,463 | 7.51 / 19.13 / 28.94 / 39.31 | 27,347 | 0 |
| writers-32 | 5,064 | 8.30 / 19.60 / 27.84 / 42.10 | 25,353 | 0 |
| batch-1 | 2,402 | 19.67 / 40.55 / 46.26 / 72.64 | 12,069 | 0 |
| batch-4 | 4,103 | 10.47 / 23.82 / 43.29 / 206.04 | 20,584 | 0 |
| batch-8 | 4,921 | 8.73 / 19.72 / 29.23 / 52.91 | 24,672 | 0 |
| batch-32 | 5,093 | 8.15 / 19.63 / 27.15 / 43.09 | 25,513 | 0 |
| open-2000 | 2,000 | 1.29 / 5.26 / 30.33 / 54.09 | 10,000 | 0 |
| open-5000 | 4,974 | 60.32 / 215.01 / 226.16 / 232.14 | 25,000 | 0 |
| custom | 1,434 | 4.42 / 14.14 / 22.76 / 32.60 | 7,176 | 0 |
| shopify | 1,332 | 4.69 / 15.26 / 23.23 / 35.44 | 6,663 | 0 |

## Hosted profiling and batching decision

The two CI runners completed all five-second diagnostics on the same staging commit. Contabo had six logical CPUs with an inherited limit of three CPU equivalents and 4 GiB. Hive had four logical CPUs with a limit of 1.5 and 3 GiB. Both used PostgreSQL 17, 128 MiB shared buffers and fdatasync. Contabo's one-minute load average moved from 4.60 to 11.80 during its matrix. Hive moved from 1.35 to 0.91. These host-wide measurements include competing workloads. Trial order and host scheduling can influence individual tail observations. [Both diagnostic logs](https://github.com/quarj0/webhook-reliability-api/actions/runs/46159016831)

| Disk-backed baseline | Contabo | Hive |
| --- | ---: | ---: |
| Outbound acceptance, events/s | 885 | 871 |
| Outbound HTTP p99, ms | 340.77 | 151.33 |
| Outbound queue / grouped transaction p99, ms | 96.85 / 131.40 | 81.38 / 91.99 |
| Managed inbound acceptance, events/s | 185 | 175 |
| Inbound HTTP / transaction / commit p99, ms | 181.32 / 177.48 / 37.15 | 186.67 / 162.55 / 48.78 |
| Inbound pool acquisition p99, ms | 1.25 | 1.34 |
| Inbound transaction-ID / WAL sync wait samples | 963 / 152 | 656 / 105 |
| Mean WAL sync time during inbound, ms | 2.91 | 2.46 |
| Inbound HTTP p99 on tmpfs, synchronous commit on, ms | 152.11 | 145.71 |
| Outbound HTTP p99 on tmpfs, synchronous commit on, ms | 304.47 | 206.54 |
| History query EXPLAIN ANALYZE execution, ms | 10.75 | 9.56 |

At 175–185 events/s, 100,000 inbound acknowledgements would take roughly nine minutes. This accounts for the historical eight-minute failure at those rates. Removing disk latency left a substantial queueing and scheduling cost. The test produced zero errors in both runners' baseline scenarios. CPU profiles on the local fixture placed kernel syscalls first in both directions. The block profile included idle background goroutines as well as client waits.

The candidate keeps the outbound batch limit at 16 and the inbound admission limit at eight. Requests already waiting for one validated route can share set-based inserts and one guarded quota debit. Ambiguous commits return an error. A definitively aborted group uses the existing individual path to resolve duplicates, configuration changes and partial quota. Every response follows the commit.

| Five-second local comparison | Baseline accepted/s | Candidate accepted/s | Baseline HTTP p99, ms | Candidate HTTP p99, ms |
| --- | ---: | ---: | ---: | ---: |
| Outbound, two tenants and concurrent history | 5,359 | 7,427 | 24.64 | 17.17 |
| Managed inbound, one tenant | 1,259 | 2,294 | 24.79 | 9.15 |

Inbound transaction p99 fell from 23.28 to 5.18 ms and the quota-related transaction-ID wait count fell from 682 to 87. Both comparisons used the same durable fixture, payloads and client counts. These short trials support testing the candidate against the full hosted engineering gate.
