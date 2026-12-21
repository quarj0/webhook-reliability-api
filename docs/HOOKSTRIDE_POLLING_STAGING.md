# Staging polling authorities (prepared, not commissioned)

This is a dev-only deployment slice. It does not remove the HTTP-only
destination fences or project/transport projection requirements. whpc_
consumer credentials are not project API keys and are one-time disclosure.
A missing or unverified database role/target will not advertise a capability.

## Operator preparation after reviewed deployment

- Use the verified Go staging target identity already used by
  HOOKSTRIDE_GO_FLEET_TARGET_ID; never use a production database.
- Create two dedicated login roles in the staging Go database as a separately
  authorized operator action: hookstride_go_polling_control and
  hookstride_go_polling_runtime. They must have no role memberships,
  elevated privileges, direct relation/column access, or schema CREATE.
  Generate and store their passwords privately; the renderer never touches them.
- From the reviewed checkout render
  `bash deploy/go-staging/render-polling-role-install.sh <staging-target-uuid>`
  and inspect the resulting SQL before the verified staging schema owner
  installs it. The transaction checks the target identity, DB name and schema
  ownership, grants exact functions to those two pre-existing roles only,
  and rejects other SECURITY DEFINER grants. No public grants or role changes.
- Connect using each actual dedicated login, not SET ROLE on an owner
  connection. Its corresponding polling_control_ready(uuid) or
  polling_runtime_ready(uuid) must return true for the exact staging fleet
  target and false for a wrong target.
- For the dev Go API only, supply HOOKSTRIDE_GO_POLLING_RUNTIME_DATABASE_URL.
  For the dev Django API only, supply HOOKSTRIDE_GO_POLLING_CONTROL_DATABASE_URL
  and the identical HOOKSTRIDE_GO_FLEET_TARGET_ID. Do not use the primary DB
  login, credential fallback, or expose DSNs to frontend/browser/Git.
  Both distinct DSNs require explicit password and sslmode=verify-full with
  validated DNS certificate on non-loopback hosts. Existing development
  Docker PostgreSQL without TLS therefore needs authorized TLS configuration
  or verified private TLS endpoint first; do not downgrade the DSN.
- Actual staging Go public v2 health advertises X-Hookstride-Polling-Stream:
  whpc-v1 only while the role and target are ready; normal HTTP health does
  not depend on optional polling. The gateway already reserves the complete
  /api/v2/ prefix for Go.

Before any live stream can be created, the canonical plan-aware publisher,
transport-aware API/dashboard and history/retention acceptance plus explicit
staging database fence replacement must be reviewed and commissioned together.
This slice does not activate a stream, alter real roles, bill a poll, or
change production.
