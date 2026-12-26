# Main-compatible Ops legacy production scope

The protected Ops console's Delivery view can read retained, authoritative Django
production queue and failure diagnostics on the current legacy backend. Its
private GET /internal/operator/delivery/ route requires the existing dedicated
Cloudflare Access assertion, explicit operator allowlist, unique active staff
account and staff rate limit. The Ops-host-only Worker maps GET /api/delivery.
No public API alias, OpenAPI route, write method, customer token or Go credential
is introduced.

The report excludes handed-off projects and the configured legacy Go pilot; it
includes internal production canaries for operational queue health. Windows are
1, 7 or 30 UTC calendar days of retained Django records by acceptance date;
last attempt time is shown separately. Queue and failure counts
are capped at 100,000; a 100,001 lower bound is explicit and individual counts
are null beyond that limit. A PostgreSQL read-only REPEATABLE READ transaction keeps queue counts, failure
counts and page records on one authority snapshot. Failure rows are paginated (30) and include only
verified scope IDs, recorded attempt data and a fixed failure category. No
request/response body, headers, receiver URL, user/account contact or secret
text is returned. Go coverage is unavailable/null, not zero or a combined total.
No Go reader role or DSN is configured. Delivery diagnostics refresh with the
shared manual/automatic 60-second cycle and display their own observation time.

Current main has no automatic-handoff receipt model. In-app replies through Ops
require a locked current assignment or a successful combined claim+reply;
release/transfer cannot reply. Existing manual, unassigned v1 staff support
requests retain their established contract. Once an in-app ticket is assigned to
an operator, its legacy unversioned write endpoint refuses changes; use the
versioned Ops desk. This is not the durable automatic-handoff fence on DEV,
which requires separate support-runtime promotion. No staff action is sent by
this candidate outside synthetic testing.

Existing private overview, health, customer/project/event reads, support
reports, ticket claim/reply, audit, and announcements remain available under
their original authorization. Privileged new workspace suspension/restore,
destination holds, refunds, billing changes, incidents/publication, consumer
group/fleet Go diagnostics and new recovery actions are not connected by this
change. The stale #992 privileged candidate cannot safely be wholesale merged;
exact migration identity and Go-role/receipt/runtime composition still required.
