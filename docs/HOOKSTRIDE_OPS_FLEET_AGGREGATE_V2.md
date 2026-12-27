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
  with mapped workspace, unexpired config, exact unexpired worker/publisher identities, current unsealed unexpired workspace grant,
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
or customer feature flag is introduced. The reviewed operator applies the separate
`dataplane/ops_fleet_aggregate_v2_draft.sql` in the existing Go database
only after verifying the authoritative delivery schema. Configure
`HOOKSTRIDE_OPS_GO_FLEET_READ_DSN` and the canonical escrow UUID
`HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID` through the existing
deployment secret mechanism. The DSN must specify a single verified TLS endpoint, `sslmode=verify-full`, the
trusted `sslrootcert`, `channel_binding=require`, and the separately restricted
`hookstride_ops_fleet_reader` login on the verified target. Grant only
USAGE on dedicated hookstride_ops schema and execute on the specific function; never grant table
or column access, schema CREATE, role memberships, privileged login
attributes, or unrelated security-definer functions. No USAGE on hookstride_data, direct unrelated function grants, or actually callable unrelated Go/security-definer functions in any application schema are permitted. Existing inherited PUBLIC invoker ACLs in hookstride_data are inaccessible without schema USAGE and are not changed. Direct table/column access in any application schema, sequence rights, role inheritance or grant options are forbidden. The separate queue-page function
would need its own reviewed role contract; it is not enabled here. Public execute is revoked. The caller verifies TLS in use and matching authenticated/effective login; the function verifies
its actual session user, exact configured target and permissions before
reading; the API validates version, target, observation times, coverage
and count invariants. SQL queries are capped by local statement timeouts.
An absent schema, mismatched target, unsafe reader or incomplete commissioning
is an explicit unavailable Go response rather than a cross-source fallback.

This draft extends but does not duplicate the separate older bounded
per-project fleet queue page and protected operator action work. No customer
data was accessed and no deployment or staff UI changes are included.


### Exact one-time owner commissioning (not automatic DDL)

The SQL file is an offline, separately approved operator action; it is **not**
embedded in Go init-schema or accepted by the generic API SQL rollout profile.
The original offline SQL path deliberately blocks ordinary controller staging until
an exact root-owned reader profile is present and the reviewed new-file Git blob
is verified; future edits are not implicitly authorized. Source merge alone
holds the currently healthy generation; no timer disable or route switch.
Its reviewed SHA256 is
`75e0dc886cc1d578d4fe33514ee9d9f56192faf05f2a1c8e3b8f72acf16831ef`.
Do not apply it until the exact current serving database/escrow identity, schema
owner and immutable candidate are verified, and the owner explicitly approves
the distinct reader role and function. Preserve the existing rollback route and
never reassign permissions from the production publisher or worker.

1. The authenticated existing administrator verifies the exact current database
   and escrow UUID, existing schema owner, no prior reader or unexpected
   permissions, and creates only `hookstride_ops_fleet_reader` as LOGIN,
   NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOREPLICATION, NOBYPASSRLS, NOINHERIT,
   with a securely generated private SCRAM credential (never echo it). Grant
   only CONNECT on the verified existing database. No role memberships in
   either direction and no database/schema CREATE or grant option.
2. The existing authenticated schema owner verifies new `hookstride_ops`
   schema absent and runs only the exact reviewed SQL transaction, which creates
   the dedicated schema and one function (no data tables). Verify exact owner,
   signature, SECURITY DEFINER, fixed search_path and exact PostgreSQL-rendered function SHA256
   `76787cc0cecce8be47ea5b4c441ed594da90ed93cc44d033f5cdf8827b9f1650`, revoked PUBLIC schema/
   function access, then grant only USAGE on `hookstride_ops` and EXECUTE on
   `hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[])` to the reader.
   Do not grant USAGE on hookstride_data, alter existing Go PUBLIC/default ACLs, or grant unrelated schema/table/sequence/
   function access. If independent effective ACL proof fails, stop; do not
   repair by broadening access.
3. Authenticate with the new reader over the exact existing TLS endpoint,
   explicit port, verified CA, verify-full and channel_binding=require. Prove
   authenticated and effective role, database, escrow singleton and actual
   bounded read; prove direct public/Go data access and wrong target are denied,
   no unrelated callable functions or role assumption. Record only booleans
   and nonsecret identities; never print the DSN or aggregate customer data.
4. After exact candidate source/immutable image, place two separately protected
   root-owned regular 0600 JSON files in the existing controller configuration
   directory (never a repo, process argv, logs or public artifact):
   `reviewed-ops-reader.json` has exactly schema_version=1, old_revision,
   candidate_revision, dsn, target_id, proof_sha256. The DSN is a direct
   PostgreSQL URI for the separate reader; verified endpoint must equal the
   current Django database host/effective port/database and CA is exactly
   `/run/hookstride-db/ca.crt`. The proof is
   `reviewed-ops-reader-proof.json` with exactly schema_version=1, those two
   revisions and target_id, database, reader_role, sql_sha256,
   function_definition_sha256, checks.
   Checks are actual true booleans tls_verify_full_channel_binding,
   exact_login_and_database, exact_escrow_target, function_only_effective_acl,
   no_untrusted_members. Hash the exact proof bytes into proof_sha256.
   The function_definition_sha256 must equal the exact reviewed PostgreSQL rendering above;
   the API also independently checks the live definition before every read.
   The controller admits only that exact new generation and initial two-key
   API environment overlay. It never changes a previously commissioned secret,
   never injects into a background service, and never injects stale or unsafe authority.
   Existing anonymous private Docker env-file preserves credential privacy.
   Before route staging the candidate independently invokes the real restricted
   reader; no aggregate is emitted. Terminal public-route recovery remains
   independent of optional reporting availability. Keep the protected authority
   until terminal rollout reconciliation; future ordinary clone generations
   retain the exact existing two environment values.

The hosted reduced-scope fixture and separate real current Django/Go schema
fixture prove source contracts in disposable databases. Neither is authority
to create a login, install SQL, grant access, change a secret or switch a
production route. Actual owner-approved role and profile evidence remains
required. The endpoint continues to report Go unavailable when not commissioned.
