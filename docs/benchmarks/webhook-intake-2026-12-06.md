# Hookstride webhook intake benchmark

On December 6, 2026, Hookstride accepted and reconciled all **4,160** synthetic webhook intake requests in an **8-second** isolated CI test at a scheduled rate of **520 requests per second**. This is a short, loopback test of a candidate intake configuration, not a measurement of public or sustained production capacity.

## Results

The numbers below are per-project percentiles from scheduled send time to receipt of the full HTTP response. The client-side measurement includes load generator queue delay. Percentiles for different projects are not pooled.

| Project | Scheduled rate | Accepted / offered | p50 | p95 | p99 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 100/s | 800 / 800 | 13.49 ms | 74.31 ms | 171.20 ms |
| 2 | 100/s | 800 / 800 | 13.06 ms | 74.24 ms | 183.56 ms |
| 3 | 100/s | 800 / 800 | 13.07 ms | 76.02 ms | 234.53 ms |
| 4 | 100/s | 800 / 800 | 13.24 ms | 71.08 ms | 113.36 ms |
| 5 | 100/s | 800 / 800 | 13.28 ms | 76.76 ms | 134.62 ms |
| 6 | 10/s | 80 / 80 | 12.19 ms | 41.31 ms | 118.91 ms |
| 7 | 10/s | 80 / 80 | 11.97 ms | 66.28 ms | 107.12 ms |

There were zero throttles, HTTP 503 backpressure responses, generator drops or unexpected request errors. Each accepted event ID matched its database receipt, and per-project event, usage, outbox and receipt counts agreed. This measured durable acknowledgment and queuing, not delivery to a destination.

Two earlier runs that day used the same test source at different revisions and also accepted every offer. Their per-project p99s were higher (379–483 ms and 619–823 ms, respectively). The latest result is a snapshot, not a stable tail-latency promise.

## Method

A fixed-rate scheduler submitted small JSON events with unique idempotency keys to the Go intake API over loopback. It did not wait for a response before scheduling later requests. The HTTP test server, generator and fresh PostgreSQL 17 Alpine fixture shared one network-isolated rootless container on a self-hosted Linux x86-64 CI runner, using Go 1.27.4, with 12 writer and 4 reader connections. There was no public edge, TLS, WAN, external destination or measured delivery time. The test uses candidate admission settings, not the deployed production configuration. It does not establish an SLA, a latency ceiling, or a sustained capacity limit.

<!-- Maintainer evidence (private repository; not for marketing copy).
Checkout: 910bb934c2b41364dbe20e6ad5bdf5b3207ec4a0.
Latest passing job: https://github.com/quarj0/webhook-reliability-api/actions/runs/47620534824/job/145990391539
Exact test: dataplane/open_loop_test.go / TestOpenLoopSevenProjectCapacity; executed by scripts/ci/rootless-docker.sh go-reliability-test.
Pull digest for postgres:17-alpine: sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73.
Latest measured completion elapsed from first scheduled release: 7.997835194 s (roughly 520.14 HTTP 201 responses/s); stated rate uses fixed 8-second offered schedule.
Prior jobs (same test source, not identical application checkouts):
https://github.com/quarj0/webhook-reliability-api/actions/runs/47611918762/job/145963296906 at 208314737e623fd533494ba1762582a4d9ef30d7
https://github.com/quarj0/webhook-reliability-api/actions/runs/47608859304/job/145953658395 at 64566172c457a2ca2988bf92c6bffe8d7fcaff31
Do not claim exact host CPU/RAM or production results; the job log does not establish these.
-->
