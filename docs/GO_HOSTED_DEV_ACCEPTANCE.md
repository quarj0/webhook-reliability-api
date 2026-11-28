# Delivery hardening and hosted dev acceptance

The cold/warm transport regression uses a trusted loopback TLS server, five forced cold connections and 35 warm requests. Verify that a warm request reuses the connection with no new TCP or TLS handshake. Report headers and TLS percentiles from the actual delivery client. This is a transport test, not public network or proxy latency; production trust, egress proxy, network policy and timeouts stay unchanged.

After backend gates pass, integrate control-plane schema and dashboard on dev. Test only explicitly allocated staging projects, credentials, destinations and quotas. Never use production API hosts or customer receivers. Enable new flags consistently across the staging replicas; apply schema changes first, prove snapshot compatibility and run a smoke test before load. Use the real public dev API, browser frontend, configured filtering proxy and controlled receiver, with separate load-generator timing. Do not disable durable commits or security controls.

Required hosted dev matrix:
- New and duplicate outbound requests, fan-out, signed inbound, invalid signature, credential revocation, and cross-project access denial.
- Routing and nested transformation preview versus actual signed delivery; replay must preserve retained payload and stable receipt semantics.
- Slow and failing receivers, circuit open/half-open/recovery, concurrent delivery cap and independently healthy destination progress.
- Bulk replay with overlap, duplicate keys, partial quota, terminal/nonterminal records and retained/pruned history.
- Cold/warm receiver latency, wakeup versus fallback polling, accepted-to-first-attempt and queue age; distinguish external time from internal stages.
- Fixed offered-rate ramps and sustained load within explicitly agreed staging capacity; verify quiet-project acceptance, p50/p95/p99, generator misses, overload versus uncertain failure, database CPU/WAL/locks, and exact billing/receipt reconciliation.
- Deployment rollout, graceful shutdown, and isolated crash/failover drills. Never kill the shared VPS or a live database as part of a routine load test.

Stop on unexpected errors, isolation/security failure, reconciliation mismatch or resource saturation. Record exact revision, flags, configuration, hardware, rates and sample sizes. Keep live dev testing separate from disposable CI and production promotion. Do not claim production SLA or maximum throughput from these short fixtures.
