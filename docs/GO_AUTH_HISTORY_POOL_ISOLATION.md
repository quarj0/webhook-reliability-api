# Go authorization/history connection isolation candidate

The Go API currently allocates 12 writer, 4 reader and 2 metrics connections.
Admission credential lookups and event history reads share the reader pool.
Introduce a candidate process-start configuration:
HOOKSTRIDE_GO_AUTH_POOL_MAX_CONNS=2 with existing project/shared admission
enabled. This splits the four existing reader connections into two admission
and two history connections; the overall maximum remains 18 per API
process. Zero or unset preserves the existing deployment. Values 1 through 3
are allowed with admission enabled. Invalid values fail startup.

Admission credential lookups, managed inbound configuration reads and payload
preview authorization use the ingress pool. Transaction-time
authorization, history authorization and metrics
queries retain their current behavior. No credential caching or extra DB
privileges. Both pools connect to the same DSN. A regression exhausts the
ingress and writer pools, verifies timeout and checks scoped history and stats HTTP reads.
The readiness probe continues checking the writer and general-reader pools;
auth pool exhaustion alone must not make healthy history unavailable.

This is an opt-in experiment, not a production setting or proof of database
CPU isolation. Other general reads and writes can still compete at PostgreSQL.
Do not activate in Coolify until CI, reviews, capacity and hosted isolation
tests pass. Compare baseline vs split under mixed ingestion/history workloads.
Count all replicas, delivery workers, sync jobs, Django and administrative
connections when budgeting a single PostgreSQL database. Do not switch the
database DSN or increase connection count solely to pass a benchmark.

With project or shared admission enabled, HOOKSTRIDE_GO_BOUNDED_AUTH_WAIT=1
opts into the isolation benchmark's 250 ms authentication queue. It allows
eight pending requests across credentials and four per credential. Active
limits remain eight overall and two per credential. Unset the flag and
restart to restore immediate rejection. Neither option changes write-time
authorization, rate limits, billing or delivery ownership.
