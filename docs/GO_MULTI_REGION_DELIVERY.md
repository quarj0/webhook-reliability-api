# Destination circuit breakers and multi-region delivery

## First increment: shared database coordination

The Go worker supports an opt-in destination circuit breaker (HOOKSTRIDE_GO_CIRCUIT_BREAKER=1). The default is off. Apply the additive schema before enabling it on a worker; ensure the worker role can select, insert and update destination_circuits. Enable all workers for the same destination together. No production flag or gateway change is included.

- State is scoped by project and destination and stored durably in PostgreSQL. Five consecutive counted receiver failures open the circuit for 30 seconds; outcomes are ordered by result commit, not send time. The thresholds are initial engineering defaults, not an SLA.
- Retryable receiver HTTP failures and transport failures count. A nonretryable HTTP response demonstrates reachability and resets the streak (it may still terminally fail that individual delivery). Proxy, configuration and network policy failures are excluded.
- Open destinations are skipped during normal claims. A race at dispatch is deferred without spending an attempt or creating an extra billable event.
- After cooldown, one leased half-open probe is allowed. A failed or inconclusive probe reopens the circuit; a reachable response closes it. An abandoned probe expires, allowing a later worker to recover it.
- Fenced generation and probe tokens prevent older in-flight results from modifying recovered circuits. Circuit updates and delivery results commit together. PostgreSQL time governs the windows; no worker-local clock is authoritative. The database is never locked during network requests.
- Retry-After remains enforced for each existing retry job. The circuit cooldown is separate. Already dispatched requests cannot be recalled.
- Validate cost and queue latency under outages before broad enablement. Current tests use a single disposable database; they are not multi-region or performance evidence.

## Multi-region architecture (separate rollout)

A global Cloudflare frontend is not equivalent to a multi-region data plane. Start with horizontally scaled regional Go workers against one authoritative regional database. Add a regional gateway only when regional data residency and failover are verified.

1. **Ownership:** assign a workspace (including all its projects and shared quota) an authoritative home region and ownership epoch. Route all intake, replay, control updates and quota writes to its owning region. Use the same ownership for incoming provider deduplication. No independent active-active writes to the same workspace.
2. **Durability:** each region has its own primary PostgreSQL, durable outbox, workers and filtered egress. Provision encrypted, isolated replica/backup storage, scoped secrets and network policies. Never send payloads across residency boundaries without policy and customer authorization.
3. **Routing:** use a global edge with a trusted workspace/source-to-region directory; keep secrets and payloads out of routing metadata. Unknown or expired ownership fails closed rather than silently selecting another region. Separate regional readiness and capacity health from the edge uptime.
4. **Failover:** a strongly consistent ownership coordinator must fence the previous writer and its worker leases before promoting another region. Carry forward receipts, quota debits, accepted events, pending outbox, attempts, circuit state and ordering checkpoints. Do not acknowledge an event until its chosen durability policy commits. Asynchronous replication can lose acknowledged writes; advertise RPO/RTO only after measured tests. If safe ownership or commit durability cannot be proven, reject new intake temporarily instead of accepting twice.
5. **Delivery:** destination-level coordination stays within the owner. Regional failover must preserve event IDs, signing configuration, leases and circuit generation. At-least-once semantics still apply; a receiver may have processed an attempt before its result was durably committed. Never promise exactly-once HTTP delivery. FIFO, when enabled, must use a defined partition key and durable owner-local sequence.
6. **Observability:** collect regional intake latency, queue age, retry/terminal outcomes, circuit state, DB pool waits, replication lag, failover duration and quota reconciliation. Avoid payloads, tokens and unbounded high-cardinality dimensions. Keep status views per region and global.

## Release gates

- Regional single-primary fault tests: worker crashes, stale lease commits, concurrent probes, circuit isolation, receipt replay and quota reconciliation.
- Independent-region simulation: partition and recover the old owner; reject stale epoch writes; verify no dual ownership and reconcile accepted events and billing after failover.
- Measure cross-region latency, recovery point and recovery time, including network partitions and DNS/edge failover. Test backup restore independently.
- Only then run a limited regional pilot, publish supported regions, document residency and migration policy, and expand incrementally. Region selection is not yet implemented.

This increment does not provision servers, introduce a global coordinator, change database topology, deploy to production or claim multi-region readiness.
