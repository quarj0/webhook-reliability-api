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
