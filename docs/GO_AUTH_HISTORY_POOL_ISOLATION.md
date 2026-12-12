# Go authorization/history connection isolation candidate

The Go API currently allocates 12 writer, 4 reader and 2 metrics connections.
Admission credential lookups and event history reads share the reader pool.
Introduce a candidate process-start configuration:
HOOKSTRIDE_GO_AUTH_POOL_MAX_CONNS=2 with existing project/shared admission
enabled. This splits the four existing reader connections into two admission
and two general-reader connections; the overall maximum remains 18 per API
process. Zero or unset preserves the existing deployment. Values 1 through 3
are allowed with admission enabled. Invalid values fail startup.

Only admission credential lookups use the dedicated pool. Transaction-time
authorization, history authorization, managed ingress, preview and metrics
queries retain their current behavior. No credential caching or extra DB
privileges. Both pools connect to the same DSN. A regression exhausts the
auth pool, verifies timeout and checks scoped event-history HTTP reads.
The readiness probe continues checking the writer and general-reader pools;
auth pool exhaustion alone must not make healthy history unavailable.

This is an opt-in experiment, not a production setting or proof of database
CPU isolation. Other general reads and writes can still compete at PostgreSQL.
Do not activate in Coolify until CI, reviews, capacity and hosted isolation
tests pass. Compare baseline vs split under mixed ingestion/history workloads.
Count all replicas, delivery workers, sync jobs, Django and administrative
connections when budgeting a single PostgreSQL database. Do not switch the
database DSN or increase connection count solely to pass a benchmark.
