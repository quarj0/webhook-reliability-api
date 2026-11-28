# Go reliability hardening

This is a development revision, not a production performance claim.

- Optional HOOKSTRIDE_GO_TOKEN_BUCKET=1 with shared admission replaces fixed-minute rate windows with GCRA (10 requests/sec, 60-request burst). Every participating replica in the home region must use the same mode; mixed modes can exceed the combined limit. The new counter uses an additive table and never changes event credits. Benchmark contention before enablement.
- Local writer scheduling now selects the least recently served waiting project, with FIFO within a project and bounded state. The three-project regression guards against starvation; global workspace-level capacity allocation remains separate.
- Circuit acquisition validates the current outbox lease after locking the circuit row. Recovery probes use the underlying lease deadline. Repeated failed probes double the base cooldown from 30 seconds up to 480 seconds; an explicit receiver Retry-After can extend that window (capped by existing 24-hour parsing). A reachable response resets the recovery streak. This does not guarantee exactly-once receiver execution.
- Routing adds exact string inequality, string prefix and missing-field predicates. Null/missing/non-string values do not match inequality or prefix. A present null is not missing. Transformations can project nested object paths (depth up to eight) into top-level output names while retaining types. Exactly one of legacy from or path must be specified. No scripts or arrays. All accepting runtimes must be upgraded before new rule configuration is published.
- Bulk replay distinguishes work not attempted before a request deadline from uncertain acceptance and includes a per-item retry delay. Retry with the same original idempotency key; do not treat an uncertain response as a rollback.
- Destination permits retain the same two-per-destination limit and share the claim constant. Further adaptive limits, per-customer settings, explicit permission rollout, and contention benchmarks remain pending.
- Kubernetes API manifests and readiness checks are already merged. Worker network policy integration and disposable cluster tests remain pending. No infrastructure or live settings changed.

Next hardening gates: open-loop noisy-neighbor and cold/warm latency measurements; actual worker permit outage and recovery stress; replay throughput and retention reconciliation; grouped and ungrouped inbound equivalence; production restore/failover and regional ownership testing. Do not call these features production-ready merely because CI passed.
