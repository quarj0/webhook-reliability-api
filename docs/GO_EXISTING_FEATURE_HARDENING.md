# Existing-feature hardening backlog

Do not mark features production-ready solely because their unit tests pass. Continue these improvements before widening the feature set.

| Area | Current hardening | Next verification or improvement |
|---|---|---|
| Dead-letter and replay | Cross-endpoint receipt regression | Concurrent overlapping batches, large failed-history paging, bulk replay throughput, retention and dashboard controls |
| Rate limiting | Shared optional GCRA, bounded burst | Compare fixed-minute and GCRA under open-loop load; configurable limits, contention analysis, multi-replica tests |
| Writer fairness | Least-recently-served, bounded project state | Cancellation under saturation, mixed request cost, workspace-level distributed admission, noisy-neighbor benchmarks |
| Destination concurrency | Shared permit cap used consistently at claim and dispatch | Actual multi-worker stalled-receiver workload, configurable cap, expiry cleanup and adaptive backpressure |
| Circuit breaker | Current job lease verification, probe deadline tied to lease | Combined circuit/concurrency fault tests, repeated failed probes, adaptive cooldowns and Retry-After handling |
| Routing and transformations | Existing bounded declarative evaluation and durable payload retention | Measure worst-case route evaluation, nested field selection, versioned control-plane sync and safe preview; reject unsupported config before publication |
| Durability | Existing process kill and isolated database WAL recovery | Sustained-load fault injection, periodic scoped reconciliation and regional failover drill |
| Kubernetes | API chart and readiness probes | Enforced worker egress policy, isolated cluster integration, DB connection budgets and rolling rollout |
| Delivery latency | Existing commit notifications and timing instrumentation | Cold/warm local-receiver benchmarks, stage-by-stage timing and reproducible performance budgets |

This increment does not enable new flags, change Coolify, install Kubernetes, or provision additional regions. Preserve existing tenant isolation, local WAL durability, billing invariants and at-least-once delivery semantics. Performance and production claims require measured evidence.
