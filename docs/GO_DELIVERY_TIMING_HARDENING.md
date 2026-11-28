# Delivery HTTP timing hardening

The optional managed-worker diagnostic HOOKSTRIDE_GO_HTTP_TIMING=1 records one sample per 100 HTTP dispatches (first dispatch included). No destination URLs, IP addresses, request headers, secrets, payloads, or event identifiers are written to these diagnostic logs. Trace collection is disabled by default.

Connection-ready, request-written, first-byte and header-arrival times are offsets from the start of HTTP dispatch. DNS, successful TCP connect and TLS handshake durations are callback timings, may overlap, and may be absent or repeat. A proxy may resolve receiver DNS itself; observed TCP connection can be to the proxy. Do not interpret these as additive phases or pure receiver processing time. A failed request does not invent a header-arrival time. Connection reuse is explicitly reported when a connection is obtained.

The HTTP transport now bounds idle connections globally (16–128 depending on worker parallelism), in addition to existing per-host limits, preserving explicit proxy and redirect restrictions.

The disposable TLS loopback test alternates 20 new connections and 20 reused connections; it verifies reuse and TLS measurements and reports p50/p95/p99 time to headers. These are fixture measurements, not Internet or production performance. Existing worker benchmarks must still compare poll vs notification, due wait, pre-dispatch, receiver headers and database result commits. No deployment flag or infrastructure change is included.

Before dev promotion, verify real proxy-path timing without logging sensitive data, compare latency under shared admission load, and stress destination permit/circuit recovery. Then run authorized staged load with dedicated test projects and destinations, explicit rate and duration ceilings, abort thresholds, reconciliation, and cleanup. Do not send aggressive test traffic to unrelated customers or production.
