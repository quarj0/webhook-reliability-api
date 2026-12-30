# Staging polling authorities

This is a dev-only deployment slice. It does not remove the HTTP-only
destination fences or project/transport projection requirements. whpc_
consumer credentials are not project API keys and are one-time disclosure.
A missing or unverified database role/target will not advertise a capability.

The role/TLS/target installation is **global to the dev runtime**, not a
workspace or project license. Once these prerequisites and the safe transport
fence are installed, the ordinary fleet reconciliation discovers every active,
eligible Production workspace and publishes its exact current project
allocations; no tenant UUID allowlist or manual per-project feature activation
is required. Free, Flex and Team have 1, 3 and 10 independent consumer groups
per polling destination respectively, subject to the existing destination and
project capacity rules. Standard Webhooks signing likewise does not require a
paid plan; its normal Go handoff/encrypted-key requirements are runtime security
guards. Scope/epoch, current grant, role identity and environment checks remain
mandatory even when product eligibility is global.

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
  ownership, grants exact control/runtime functions to those two pre-existing roles and
  two projection functions to the existing restricted fleet publisher,
  and rejects other SECURITY DEFINER grants. No public grants or role changes.
- Connect using each actual dedicated login, not SET ROLE on an owner
  connection. Its corresponding polling_control_ready(uuid) or
  polling_lease_runtime_ready(uuid) must return true for the exact staging fleet
  target and false for a wrong target.
- Provision the runtime login URL as a single line in `runtime.url` on
  the stack's private `polling_credentials` volume (owner 65532, mode 0400).
  Mount the CA there too when required, using sslrootcert=/run/polling/ca.pem.
  Only go-api mounts this volume, read-only. Fleet ingress discovers and
  rechecks it every 30 seconds, including after atomic replacement. A missing
  or invalid login leaves leases unavailable without interrupting HTTP intake.
  For the dev Django API only, supply HOOKSTRIDE_GO_POLLING_CONTROL_DATABASE_URL
  and the identical HOOKSTRIDE_GO_FLEET_TARGET_ID. Do not use the primary DB
  login, credential fallback, or expose DSNs to frontend/browser/Git.
  Both distinct DSNs require explicit password and sslmode=verify-full with
  validated DNS certificate on non-loopback hosts. Existing development
  Docker PostgreSQL without TLS therefore needs authorized TLS configuration
  or verified private TLS endpoint first; do not downgrade the DSN.
- Actual staging Go public v2 health advertises X-Hookstride-Polling-Stream:
  whpc-lease-v1 only while the lease role and target are ready; normal HTTP health does
  not depend on optional polling. The gateway already reserves the complete
  /api/v2/ prefix for Go.

- After verified preparation, the config-sync service may receive the
  separately authorized HOOKSTRIDE_GO_STAGING_POLLING_PUBLISHER_DSN for the
  existing hookstride_go_fleet_publisher (not the schema-owner DSN). The same
  strict TLS target rules apply. The read-only preflight must succeed on that
  actual login. The owner refresh clears the polling admission epoch for changed or
  unverified polling snapshots and emits only HTTP delivery configurations;
  exact unchanged current snapshots remain available during routine refreshes; restricted publication then checks
  the exact project/workspace, handoff, current allocation, grant epoch,
  generation, and a fresh runtime receipt. Its permitted group limit comes
  only from the approved Django escrow plan. A missing or stale receipt
  leaves polling unavailable without degrading existing HTTP delivery.

Before any live stream can be created, the transport-aware API/dashboard,
lease protocol and history/retention acceptance must be reviewed together.
The lease-ready role receives the lease readiness, claim, ack, and renew
wrappers only; old cursor wrappers are explicitly revoked. The existing
three-function role keeps polling and acking during rollout. Renewal is
available after the exact fourth grant becomes visible; no customer switch.

A worker processing one item can POST its existing lease ID and decimal
position to `/api/v2/polling/{project}/{destination}/{consumer}/renew/` using
the same scoped polling credential, with both read and ack permission.
The receipt gives the new absolute expiry for that position only. Renew
before expiry; each heartbeat reserves up to 60 seconds, never more than
five minutes from claim. An expired, superseded or already acknowledged
lease cannot be renewed. Another worker can reclaim unacknowledged items after expiry, credential
revocation or a change to the active lease epoch.
If an ack response is lost, retry the exact credential, lease and position
within 15 minutes and 256 positions of the consumer cursor (and before
retention prunes the item). A committed ack returns the current contiguous
offset without processing or advancing again; an uncommitted expired ack
still returns a conflict. Polling remains at-least-once. Run the
separately authorized render-only transport activation after the actual
role and worker-retention tests succeed:
`bash deploy/go-staging/render-polling-transport-activate.sh <staging-target-uuid>`.
The script verifies the exact staging receipt, owner, role grant and transport
guards, replaces only the HTTP-only constraint, and updates the same scoped
retention function without broader grants. Inspect SQL before execution.
Do not run against main or the real production database.

Workers POST to /api/v2/polling/{project}/{destination}/{consumer}/poll/
with an opaque whpc_ credential and a batch limit of 1–10. Each returned
delivery includes its stable string position, lease_id and lease_expires_at.
Workers in the same group claim disjoint eligible positions, with a fixed
60-second lease and at most 100 positions outstanding beyond the committed
cursor. POST to the corresponding /ack/ with that individual position and
lease_id using the exact credential. Acknowledge only successfully processed
deliveries. The committed group position advances only across contiguous
successful acknowledgements; expired or old-epoch unacknowledged work is
redelivered. Poll/ack do not charge intake quota. Different consumer groups
are independent. A read-only credential can claim but cannot ack; use read
plus acknowledgement permission for normal workers. Empty poll rate limits
return Retry-After. Stale lease acknowledgements return 409; the consumer
should not process an old lease as confirmed.

Code preparation and disposable tests do not activate a real stream, alter
real roles, bill a poll, or change production.

## Stock Coolify staging installation

Before deploying both stacks, create the internal Docker network
`sudo docker network create --internal hookstride-staging-polling-db` once.
Only the Django API and Go Postgres may join. Both stacks must run on the
same host. Use the reviewed sync image from this release. On the Docker host
with Python 3, Bash and OpenSSL installed, run:

```bash
sync=$(sudo docker ps -q --filter 'name=^/config-sync-')
dir=$(sudo mktemp -d)
sudo docker cp "$sync:/opt/polling/." "$dir/"
sudo python3 "$dir/deploy/go-staging/install-polling.py"
sudo python3 "$dir/deploy/go-staging/install-polling.py" --apply
```

The first invocation checks the stack identities and mounts. The second
enables Postgres TLS on stock staging with a one-year pinned certificate
(schedule renewal before expiry), provisions separate restricted logins,
installs the reviewed grants and transport guards, and verifies the actual
logins over TLS. Existing role passwords are preserved. If prompted, enter
the existing restricted publisher password only at the local hidden prompt.
The installer refuses unrelated TLS configurations. Keep the three private
volumes with their corresponding database across redeploys. Do not expose
the Docker socket inside any service.

After the next fleet refresh check the response headers of GET /api/v2/health/
for X-Hookstride-Polling-Stream: whpc-lease-v1 and reopen Destinations. The
health header confirms the lease service only. Creating a destination also
requires current project allocation, management permissions and destination
capacity. Never replace a restricted login with the owner.
