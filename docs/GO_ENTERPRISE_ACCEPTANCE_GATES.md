# Go enterprise reliability acceptance gates

These are engineering release requirements, not current production guarantees. Europe is the initial home region; regional deployments and spending are deferred until justified by measured demand.

## 1. Correctness first

- At-least-once delivery, stable event IDs across retries, signed requests, explicit manual replay semantics, and durable idempotency receipts. Never promise exactly-once receiver execution.
- Process-kill, PostgreSQL abrupt shutdown and WAL recovery, uncertain response recovery, worker lease expiry and stale result fencing. Exercise only disposable infrastructure in CI.
- Reconcile acknowledged IDs, receipts, event records, queue entries and quota debits in the fixture. For single outbound acceptance with keys and no delivery or pruning, the counts must agree. In production the counts are not universally equal: fan-out has multiple delivery records per receipt; incoming metering charges once per distinct notification; terminal delivery removes outbox rows; receipt/payload retention differs; keyless submissions may have no receipt. Implement a scoped reconciliation ledger/checker that models those differences before enabling periodic production alerts.
- Verify no unacknowledged partial commit, lost acknowledged job, or duplicate bill from reusing the same key within the supported receipt lifetime. Receiver-side deduplication remains required. Test database failover separately from local WAL crash recovery.

## 2. Overload and fairness

- Return 429 or 503 with Retry-After for temporary overload before accepting work. Quota exhaustion is a distinct error, not a transient retry.
- Enforce per-project/workspace request limits and admission shares across all credentials, not merely API-key-local limits. Bound memory, queues and connections; test a noisy tenant alongside quiet tenants.
- Existing grouped intake is route-scoped. Measure hot quota rows before changing metering. Preserve atomic quota/receipt/outbox correctness; consider exact bounded escrow/reservations rather than unconstrained asynchronous accounting.
- Measure managed inbound grouping and fallback paths. Keep load shedding observable and distinguish accepted, rejected and uncertain outcomes.

## 3. Delivery engine and timing

- Existing Go retry schedules, jitter, dead-letter history, bulk replay, optional shared circuit breaker and commit notifications must remain covered by tests. Add per-destination concurrency/rate limits and optional FIFO, then adaptive concurrency. Preserve pending jobs during circuit pauses.
- Validate SSRF protections (DNS resolution, private ranges, rebinding, proxy isolation, redirects), signing/rotation and timeouts against the deployed network path.
- Define queue wait as due time to claim (not scheduled backoff), pre-dispatch as the measured internal interval before sending, receiver response as dispatch to headers, and total elapsed separately. Current claim timing may overlap the due-wait/pre-dispatch intervals; do not sum dashboard values as disjoint measurements without verifying their boundaries. TLS/DNS/connection setup may occur within HTTP dispatch, not pre-dispatch.
- Test cold versus warm connections with 20–50 events; compare a private CI loopback receiver with an authorized external receiver. Never relax production egress protections to benchmark localhost. Exercise notification wakeups versus fallback polling, pool wait, claim, config resolution, HTTP setup and response, and result commit.
- Candidate goals for idle, warm, same-region fixtures: queue wait and internal processing each under 10 ms. Measure before promising; external network latency is not under Hookstride's control.

## 4. Published limits and SLOs

- Dedicated hardware open-loop fixed-rate tests, reporting offered/accepted/rejected rate, p50/p95/p99 for acceptance and accept-to-first-dispatch, oldest queue age, fairness, resource saturation and reconciliation.
- Closed-loop load results are useful but not capacity guarantees. Test sustained load, bursts and outages with the exact deployed configuration.
- Candidate first-attempt SLO: 99.9% of eligible accepted events begin a first attempt within 5 seconds. Define exclusions, observation window, denominator, missing data and alerting before adoption. Publish measured throughput and limits, not aspirational claims.

## 5. Operations and regional architecture

- Add bounded-cardinality OpenTelemetry metrics and traces, queue depth/age, retries, failure causes, pool saturation, admission outcomes, alerts and runbooks.
- Establish HA/PITR and restore drills; measure RPO/RTO. Plan partitioning, retention and safe schema migrations with old/new runtime compatibility and deploy draining.
- Multi-region architecture: home-region ownership per workspace, strongly fenced failover, no independent writers for the same quota/receipt, tested replication and residency. See GO_MULTI_REGION_DELIVERY.md. Cloudflare can route and protect traffic but cannot substitute for durable database failover.

## 6. Security and compliance

- Tenant isolation (evaluate PostgreSQL RLS with pooled sessions), authorization tests, audit records, encryption at rest and in transit, key rotation, SSO/RBAC and least-privilege administration.
- Maintain independent status reporting, incident review, and security/restore evidence. SOC 2 preparation requires defined controls and an independent audit; do not claim certification or compliance prematurely.

## Release sequence

Correctness and crash gates -> overload/fairness -> delivery isolation and timing -> published measured limits -> operations/HA -> security/compliance evidence. Security defects remain urgent at every stage. Customer configuration, dashboard integration, verified production rollout and CLI v1.0.0 remain separate release steps.
