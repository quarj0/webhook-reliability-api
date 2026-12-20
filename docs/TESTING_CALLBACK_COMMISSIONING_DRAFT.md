# Testing callback commissioning gates (not enabled)

The operator SQL in dataplane/testing_provisioning.sql is deliberately not in
dataplane/schema.go, migrations, roles or services. Install nowhere until the
following qualification and attestation are reviewed. The existing production
writer may own the project schema; it must not own or inherit the isolated
commissioning functions or their ownership role. PUBLIC revocation alone does
not constrain an owner.

## Canonical attestation
- Canonical identity is Django Project.id, Project.account_id and
  Project.environment == testing, and the current authenticated active
  AccountMembership(id, user_id, account_id, role, updated_at). Resolve via
  get_project_membership against the actual tagged project and require active
  owner/admin for initial workspace commissioning; normal source mutations
  retain the narrower policy approved for that project. Never accept account
  identity, environment, cap, callback origin or actor ID from the browser.
- A private control-plane commissioning task locks the selected project and
  membership rows, verifies both active and same account, checks deployment
  identity and the immutable Testing environment, then persists an audited,
  one-use, short-lived intent: project UUID, canonical workspace UUID, actor
  user and membership IDs, membership revision, project config/admission
  generation, deployment identity, environment, allowed operation, nonce,
  approved server-side policy ID, issued/expiry times. This is a new contract,
  not a field available today. The operator DB session identity/change_ref in
  the local SQL identify a trusted executor; they are not membership evidence.
- The independent Testing publisher reads the persisted intent over the
  private control-plane trust boundary and revalidates membership, project,
  policy, selected environment, deployment and generation before consuming
  it once. Record intent and consumption IDs with the Go binding and audit
  receipt. Publication must be monotonic, refusing cross-workspace adoption,
  stale generations and expired evidence. Stable matching identity is needed
  for idempotent reprocessing. Existing read_locked_configuration in
  apps/controlplane/go_project_sync.py is Production-only and must not become
  the Testing publisher.
- Membership/project revocation must invalidate outstanding intents and
  revoke the projected source/activation. Revalidate on publish and before any
  refresh of the short Testing projection. Stale/unreachable publisher must
  never renew. The private worker should derive its public Testing ingress
  origin from deployment-owned approved configuration and select no-network
  execution; this draft accepts no URL and publishes no config.
- Do not expose the capability until revocation/reconciliation behavior under
  partition is specified and exercised, with truthful maximum delay. A point
  in time Django snapshot alone does not give immediate cross-database
  revocation. The Testing-only store/lease fences stay authoritative.

## Role qualification before applying the operator SQL
- Enumerate actual Production app/edge/worker/control-sync credentials, schema
  owners, role inheritance/memberships, replicas, and default privileges.
  Deny installation if any runtime role is a superuser, owns the prospective
  Testing commissioning objects, or can inherit/SET ROLE into a role with
  these powers. Owner and superuser access is not eliminated by REVOKE PUBLIC.
- Separate no-login Testing owner, dedicated narrowly-scoped authenticated
  Testing publisher, and separate future receipt-invoker principal. Do not
  assume schema ownership grants are harmless. A shared Production owner
  or generic GRANT ALL is disqualifying. Do not add any role grant in this
  draft. Before rollout require a reviewed installer with narrowly enumerated
  privileges, or a reviewed narrowly owned function boundary with no dynamic
  origin, never granting direct modification to app-serving roles.
- Disposable production-like role rehearsal: each runtime/service role must
  have no execute on provision/revoke functions; no insert/update/delete on
  policy, audit, binding, grant or source authority; no inheritance path into
  the operator role; no access to Testing tables from Production history or
  worker reads. Receipt invoker must be unable to mint authority, alter
  grants, or write Production stores. Test actual installed role sets and
  supported rollback builds rather than only PUBLIC. Audit principal and
  change IDs must be truthful and auditable, not arbitrary request strings.

## Dormant Django checkpoint
The additive Django migration creates an internal policy/deployment binding,
one-use canonical membership intent, and inert local outbox. Issuance checks
active owner/admin membership. Staging locks and revalidates the exact Testing
project/workspace, actor, membership revision/role, deployment, binding generation,
supported policy version and validity. The local outbox is not an external
publication or runtime capability.

Positive Testing fixtures use rollback-only DDL in disposable PostgreSQL.
Both existing Production-only project acquisition/storage constraints remain
intentionally intact. Applying this migration cannot create real Testing
projects, expose a route, provision a provider, or establish provider readiness.
The next private publisher must revalidate, consume and project once using the
qualified Testing roles above, and prove end-to-end isolation before activation.


The private Django-side `read_staged_testing_binding` checkpoint can recover
stable point-in-time evidence for an exact approved deployment. It locks and
revalidates the outbox and the current canonical project, membership, and policy;
a shortened binding cannot extend the original evidence. Reads neither consume
nor extend the intent and do not dispatch any database or network write.
This is not a trusted cross-store publication protocol; those role, revocation,
and reconciliation gates remain required.
