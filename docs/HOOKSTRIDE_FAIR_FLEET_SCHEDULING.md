# Fair delivery scheduling on a commissioned fleet

The Go fleet offers one ready workspace, then the next ready project in that
workspace, then the next ready HTTP destination in that project. It advances
the three exact keyset cursors and wraps at the end, so a workspace with many
projects and a project with many ready receivers do not get extra turns at
the outer levels. Cursors are stored durably; the pool does not cache an
unbounded tenant list, and no locks span a receiver request. The verified
workspace map is not granted to the worker.

A commissioned delivery project may predate workspace intake registration. A
separate durable project-only compatibility lane rotates such projects without
inventing a workspace identity. It and the verified workspace lane alternate
when both have ready work; idle lanes are borrowed immediately. Exact worker,
epoch, configuration, destination and claim authority remain mandatory for
both lanes. A subsequent workspace mapping automatically moves the project
into workspace rotation without restarting the worker.

For each ready destination the preferred lane cycles through three fresh
offers and one recovery offer. Recovery here means retries, expired claims,
and automatic recovery jobs, not explicitly submitted manual replays. A
worker borrows the other lane if the preferred one has no currently claimable
job. The 3:1 target applies to offers when both lanes have work; concurrent
claims, circuits, throughput limits, and retries can change observed rates.
The selector never claims a delivery. The transactional claim, project scope,
lease fencing, pause state and transport gates still authorize actual delivery.

This is backend-only and does not need a customer switch or workspace pilot.
The exact database target, lease ownership and role installation are
infrastructure prerequisites, not plan changes. A pre-upgrade database still
uses the existing commissioned dispatcher. On a current staging fleet,
install the additive schema from the reviewed Go image, then render and inspect
the concurrent index preparation and narrow grant with `deploy/go-staging/render-fair-delivery-grant.sh`.
Readiness remains false unless all required indexes are valid. An interrupted
concurrent index build requires the operator to inspect and repair that exact
index before reapplying the grant. Never run this against a production database. Revoke these two function
grants and restart the Go worker for an emergency rollback; outbox leases and
accepted work are unchanged. Do not use a privileged DB login as the worker.

Run isolated open-loop capacity and noisy-neighbor drills before setting
production throughput or latency expectations. Real PostgreSQL integration
validates fairness and fences, not a production capacity promise.
