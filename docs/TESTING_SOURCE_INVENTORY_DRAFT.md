# Persisted Testing source inventory, not enabled

This internal Django slice reads actual `IncomingSource` rows for one canonical,
active project tagged Testing and performs one version-checked display-name
change. The existing #991 lock/revalidation checks require active owner/admin
membership and a live deployment binding; the expected deployment identity
comes from trusted service configuration. The model projection omits secrets,
URLs and setup credentials. A Production project/source, stale revision or
mismatched deployment never falls back to mock, browser or Production data.

The PostgreSQL fixture relaxes the project fence only inside its rollback-only
transaction. It uses actual ORM persistence to confirm repeat reads after a
different project is refused, unchanged Production and Testing credentials,
and immediate scope revocation. This is not browser acceptance.

No new URL, database migration, permission, quota, Go publication or worker
is added. The dashboard is not wired to these internal functions. For real
DB-backed mode switching, the product still needs:

1. `GET /control/v2/projects/?environment=testing` already filters active
   memberships and the requested environment, but the database cannot hold
   a live Testing project. `POST /control/v2/projects/` delegates to
   `create_project`, which fails closed for Testing. A separate authorized
   create/select contract must preserve the immutable mode and mint no
   Production key or quota; the existing detail route alone is not that proof.
2. Environment-aware source inventory/CRUD, destination inventory, canonical
   supported provider/permission policy and a Testing-only BFF, never its
   Production setup/secret URLs or browser mocks. The regular
   `projects/{id}/incoming/sources/` family checks project membership and
   role, but its shared lookup does not discriminate environment; its source
   create/detail/secret behavior must stay Production-only when a Testing
   project can exist, or explicitly dispatch to separately scoped Testing
   behavior. The dormant slices are not an external API shape and do not
   establish provider readiness.
3. Qualified separately scoped commissioning/publisher with revocation
   reconciliation, a Testing budget and simulation execution that cannot
   contact external delivery destinations, plus accurate history/expiry.
4. Signed-in staging acceptance across Testing to Production to Testing,
   browser reload and a second browser session, with two workspaces, revoked
   access, no Production writes and a verified 48-hour cutoff. Current disabled
   UI behavior is not proof of this server contract.
