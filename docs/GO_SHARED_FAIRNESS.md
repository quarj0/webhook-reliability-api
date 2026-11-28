# Go shared admission and destination concurrency

Development-only rollout. Defaults remain unchanged unless explicitly enabled on all participating processes sharing the authoritative regional database.

## Shared project request rate

HOOKSTRIDE_GO_SHARED_ADMISSION=1 enables the existing local admission cap plus a shared PostgreSQL fixed-minute request counter (600 authenticated mutation requests per project per minute). All project API keys, replays and authenticated inbound deliveries share the same counter on a database. Duplicate and invalid-body authenticated requests can consume request budget; this counter never debits purchased event allowance. A batch counts as one request, not one request per event. Temporary limit responses are HTTP 429 PROJECT_RATE_LIMIT with a conservative Retry-After of 60 seconds. Database failure fails closed as 503. The fixed-minute window permits a boundary burst; it is not a sliding-window limit or a throughput guarantee.

An optional second flag, HOOKSTRIDE_GO_TOKEN_BUCKET=1, selects a shared GCRA limiter (token-bucket equivalent) with 100 ms token spacing (600 requests/minute sustained) and 60-request burst capacity. It uses a separate bounded row per project and returns Retry-After: 1 on exhaustion. All accepting replicas must switch together, after schema initialization; mixed modes use separate counters. The switch resets rate-limiter state, not purchased quota or idempotency receipts. Database timestamp ordering is conservative under lock contention. Measure before enablement; this still performs a shared database update on each admitted request.

## Fair writer admission

A bounded local scheduler allows at most 12 admitted writer operations, matching the current writer pool size. It prefers the least recently served waiting project, preserves FIFO within each project, and cancels waiting operations after 100 ms. State is removed once a project has neither active nor waiting operations. Existing four-per-project and 32-total admission caps apply. Temporary saturation returns 503 with Retry-After. This is fair request admission, not a reservation of individual PostgreSQL connections, guaranteed weighted fair scheduling, or distributed workspace-wide fairness. Authentication and ingress prechecks can still saturate independently. Benchmark the added shared-counter write and scheduler under idle, burst, and open-loop noisy-neighbor workloads before enabling. Do not weaken durable quota accounting.

## Destination delivery concurrency

HOOKSTRIDE_GO_DESTINATION_CONCURRENCY=1 enables a shared cap of two in-flight dispatch permits per project/destination. Claim selection skips destinations with two live permits. A short transaction locks the destination row, checks current job lease and remaining lifetime, cleans expired permits and reserves capacity. No database transaction is held across receiver HTTP. Contention defers the job without incrementing retry attempts or event allowance. Result commit releases the matching permit atomically with fenced result persistence. A crashed worker's permit expires with its job lease. In-flight network effects cannot be recalled; at-least-once delivery remains the contract. Enable all worker replicas together; mixed old/unlimited workers bypass the cap. Measure contention and expiry cleanup before production rollout.

Schema initialization is additive. Neither flag is enabled in production or Helm defaults by this change. No new Redis, Kubernetes cluster, VPS or region is needed. A single authoritative database per region is assumed; cross-region fencing and failover remain separate. Per-customer configuration, per-workspace fairness, adaptive limits, telemetry and live deployment remain outstanding.
