# Tenant scope and PostgreSQL RLS audit

Baseline: backend-dev at `827256f13f4a83eb9f86a3302964566b1fa61a45`.

## Observed controls and gap

The Go data-plane SQL schema and migrations in the repository baseline do not
declare PostgreSQL RLS policies. Project-scoped SQL joins, foreign keys and
application authorization are useful controls but are not equivalent to
database-enforced RLS. Live database policy catalogs, effective roles and
Django-managed tables have not been verified in this audit.

The public Go API's write/replay admission lookup previously verified the key
digest, project state and credential expiry/revocation without the requested
operation permission. The actual event write and replay transactions separately
checked scopes. This was an authorization gap in the earlier capacity and rate
admission path: a key without write or replay permission could reach project
admission. The deployed restricted-key issuance fence
(`go_api_key_legacy_scope_only`) limits exposure; no cross-tenant event disclosure
or mutation has been established.

The patch checks the relevant operation (`events:write` or `events:replay`)
before project admission, partitions in-flight authorization coalescing by
digest and operation, rejects unknown scopes and preserves transactional
authorization. Existing legacy credentials retain their schema-defined
permissions. Read and metrics handlers continue their own SQL scope checks.

## Regression coverage

- Simultaneous write and replay authorization using the same digest must not
  share an authorization result.
- Authenticated keys lacking the operation permission must not consume project
  admission rate budget.
- A write-authorized key targeting a foreign destination remains denied; the
  foreign project's budget and events must remain unchanged.
- Read, list, stats, replay receipt confidentiality and revoked key checks
  continue to run in the disposable restricted-key fixture.
- The fixture opens the issuance fence only in its disposable database; this
  change does not open that fence in deployment.

## Separate database RLS follow-up

Before enabling or certifying RLS, enumerate tenant-owned Django and Go tables,
their relationships, actual API/worker/config-sync/migration roles and grants.
Inspect `pg_class.relrowsecurity`, `relforcerowsecurity`, `pg_policies`,
`pg_roles.rolbypassrls`, table ownership and SECURITY DEFINER paths. Verify
that authenticated scope is derived from authorized server state and cannot be
supplied by an untrusted client. For any transaction-local context, test pool
reuse, absent context, rollback, concurrent requests and cross-tenant
background operations.

Roll out per-table policies with paired USING/WITH CHECK as appropriate, least
privilege and explicit treatment of owner and privileged-worker bypasses.
Prove isolation as each actual runtime role, including reads, inserts, updates,
deletes, joins and aggregation for two tenants and two environments wherever
supported. Preserve migrations, synchronization and legitimate background
delivery. Do not claim live RLS enforcement or switch on blanket RLS before
staging evidence establishes these conditions.

No production or frontend behavior change is included in this patch.
