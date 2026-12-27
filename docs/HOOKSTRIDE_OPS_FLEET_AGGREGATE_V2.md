# Ops fleet aggregate v2 (backend-only draft)

`GET /internal/operator/v2/aggregate/?days=7` uses the existing separate
Cloudflare Access operator assertion and operator email allowlist.
Allowed UTC windows are 1, 7 or 30 days; there are no tenant-filter, project,
destination or write actions. Existing Ops overview, queue page proposal and
staff actions are unchanged.

The response includes two independent sources and **no combined total**:
- Django: retained records for legacy Production projects without a Go
  handoff (including exclusion of the legacy configured Go dashboard project).
- Go: retained records of currently active, commissioned Production projects
  with mapped workspace, unexpired config, exact worker/publisher identities, current unsealed unexpired workspace grant,
  exact allocation/epoch/project binding and nonzero handoff authority.
  The count of active Production projects outside this coverage is explicit.
  This is not a claim that all historical traffic is present. Go history
  retention varies by project.

Django report queries use one read-only repeatable-read snapshot on PostgreSQL;
source observations are independently timed, not a combined snapshot.
Both sources report event counts by state (including credit-held/expired),
queue due/scheduled/delivering and expired leases, with the oldest due age.
Internal workspace exclusions apply to history, not operational queue health.
The result is bounded to 100,000 sampled event rows and separately 100,000
queue rows. Above a bound the corresponding metric object is null and a
lower bound of 100,001 is shown. Unreachable or malformed source receipts
are unavailable/null, never represented as zero. If both sources fail the
API responds 503. There are no raw event IDs, project/workspace IDs,
payloads, receiver URLs or credentials in the response.

## Private Go commissioning contract

No automatic schema initialization, login creation, grants, deployment
or rollout flag is introduced. The reviewed operator applies the separate
`dataplane/ops_fleet_aggregate_v2_draft.sql` in the existing Go database
only after verifying the authoritative delivery schema. Configure
`HOOKSTRIDE_OPS_GO_FLEET_READ_DSN` and the canonical escrow UUID
`HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID` through the existing
deployment secret mechanism. The DSN must specify a single verified TLS endpoint, `sslmode=verify-full`, the
trusted `sslrootcert`, `channel_binding=require`, and the separately restricted
`hookstride_ops_fleet_reader` login on the verified target. Grant only
schema usage and execute on the specific function; never grant table
or column access, schema CREATE, role memberships, privileged login
attributes, or unrelated security-definer functions. No unrelated Go function execution or callable security-definer access in any application schema
(including inherited PUBLIC grants), direct table/column access in any application schema, sequence rights,
role inheritance or grant options are permitted. The separate queue-page function
would need its own reviewed role contract; it is not enabled here. Public execute is revoked. The caller verifies TLS in use and matching authenticated/effective login; the function verifies
its actual session user, exact configured target and permissions before
reading; the API validates version, target, observation times, coverage
and count invariants. SQL queries are capped by local statement timeouts.
An absent schema, mismatched target, unsafe reader or incomplete commissioning
is an explicit unavailable Go response rather than a cross-source fallback.

This draft extends but does not duplicate the separate older bounded
per-project fleet queue page and protected operator action work. No customer
data was accessed and no deployment or staff UI changes are included.
