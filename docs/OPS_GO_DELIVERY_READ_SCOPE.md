# Ops Go delivery read scope

A staff operator can request `GET /internal/operator/delivery/?view=queue&project=<uuid>`
for a single Go-authoritative Production project. The response reports
`scope: "project"`, `data_source: "go"`, the observation time and the five
queue fields used by the Ops design. It uses the existing scoped Go
metrics API once. The queue is current work, not the one-day event cohort
selected to minimize the query cost. A missing project, a project without
Go authority or a bad upstream response is not reported as a healthy zero.
Existing failures and overview paths are unchanged.

A reliable fleet endpoint cannot add together sampled project pages or
promote this response to fleet scope. The Go routes currently authenticate
one project per history credential, and scanning those credentials at the
Django edge would be unbounded and could mix stale control-plane data with
authoritative Go delivery state. A fleet read needs a dedicated private,
read-only service identity, never the configuration sync/commissioning
credential. Bind its queries to verified production scope and preserve the
configured internal-workspace exclusion where relevant. The first fleet
contract should provide fixed-shape queue aggregates and a keyset-paginated
failed-event projection from Go, with statement timeouts, coverage and a
sampling timestamp. The two planes must not both count the same project
during authority handoff.

The current Go polling tables are an inactive storage foundation under the
HTTP-only transport fence. A polling dashboard requires the running
consumer-group authority, not synthetic rows or an enabled flag inferred
from SQL schema. After commissioning, the same private boundary should
return paginated group-level counts and the oldest retained unacknowledged
item, using complete project/destination/item joins. A retention gap must
be reported separately from retained backlog; arithmetic over positions
alone must not be treated as a count of existing events. Do not return
polling credentials, payloads, signatures or receiver URLs.

## Production queue inventory

`GET /internal/operator/delivery/?view=queue_inventory&after=<uuid>` lists
up to 25 Production projects in UUID order. The cursor is optional and is
the last returned project ID when another page exists. A project remains
visible even if inactive so operators can see its retained backlog.

The page reports current Django queue gauges only for projects that have
not moved to Go. A Go-owned project (including the configured legacy pilot)
has `queue: null`, never a false zero: use the separate project-scoped Go
queue route for an individually authorized sample. Ownership and Django
counts are observed in a single query. No upstream Go requests, snapshot
credentials, whole-fleet sums or response caching are involved. Page results
are observations at their own timestamps, not a consistent fleet snapshot
across requests.

## Active commissioned Go queue pages

`GET /internal/operator/delivery/?view=go_fleet_queue&after=<uuid>`
uses a separate function-only role on a pinned Go database. It returns
one page of up to 20 active, unexpired, commissioned Production projects,
including internal canaries. Its queue scope is retained Go outbox work,
not cross-plane delivery totals, and it does not collect payloads,
credentials, receiver information, or data outside the confirmed scope.
The page may be empty. No configured or reachable private reader returns
503 rather than an empty successful fleet. If a project has over 1,000
queued rows, per-state counts and oldest age are null with a lower bound
of 1,001; the function does not count beyond that threshold. Pages are
point-in-time views with separate timestamps.

The optional `ops_fleet_queue_draft.sql` is not installed at startup.
Use the paired `ops_fleet_queue_rehearsal.sql` in a disposable database
before configuring an isolated reader. The supported role is
`hookstride_ops_fleet_reader`: a separate nonmember login with USAGE on
the schema and EXECUTE on only `ops_fleet_queue_page_v1(uuid, uuid)`.
Do not grant it base table, schema CREATE, publisher, or commission
permissions. PUBLIC cannot execute the function. The function verifies its
caller and pinned database identity and refuses roles with base table or
column access to the Go schema. The control plane uses a dedicated
`HOOKSTRIDE_OPS_GO_FLEET_READ_DSN` and canonical
`HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID` with a read-only transaction
and short statement timeout. It never falls back to the sync login.

These Go pages are separate from Django queue inventory. They do not
justify combining pages into a cross-runtime or fleet-wide snapshot;
historical and inactive project coverage is intentionally not inferred.
