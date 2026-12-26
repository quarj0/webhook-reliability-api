# Release 2 first clean production launch (same existing database)

This is the one-time owner procedure, not an automatic rolling update. Do not
run the destructive step before exact main CI, immutable runtime publication,
and owner approval of the final plan. All historical accounts/data have been
classified by the owner as their own tests. Keep their encrypted final archive.
No alternate database, bridge package, paid checkout activation, app-role
elevation, public database port, or ordinary controller guard changes.

Use a trusted checkout of the **actual merged main revision**, on the production
host in root-only shell (no shell tracing, no printing env or DSNs). Existing
production route and lock: `/data/coolify/proxy/dynamic/hookstride-production-api-cutover.yaml`,
`/root/.config/hookstride/production-traffic-cutover.lock`. Use absolute paths
for the checkout and existing production root-owned credential/config files.
Variables below are actual observed/approved values, never example passwords or
guessed names. Stop on any mismatch; no force-kill or automatic restore.

## 1. Immutable images and reversible maintenance

```sh
umask 077
python3 scripts/ops/verify_production_candidate.py "$RUN_ID" --kind runtime
systemctl disable --now hookstride-api-rollout.timer
systemctl is-active hookstride-api-rollout.service # must be inactive, do not kill
test ! -e /root/.config/hookstride/pending-managed-rollout
test ! -e /root/.config/hookstride/pending-full-stack-rollout.json
```

Verify receipt exact current main revision and the three immutable
`@sha256:...` registry references; the old serving revision is the archived
4552257 runtime, not latest main. Record exact old API, worker, beat,
delivery-recovery and all extra old candidate container IDs using Docker inspect
metadata **without environment output**. Record the owner read-only quiescence
and Paystack history evidence. Persistently disable Coolify deployment/restart triggers for
those exact old services; never stop PostgreSQL itself.

```sh
docker run -d --name "hookstride-prod-fresh-maintenance-${REV:0:7}" \
  --network coolify --label traefik.enable=false --read-only --cap-drop ALL \
  --security-opt no-new-privileges:true --restart unless-stopped "$DJANGO_IMAGE" \
  python -B scripts/ops/production_fresh_maintenance.py
```

Create a root-owned 0600 JSON inventory: `old_active` maps `api`, `worker`,
`beat`, `delivery-recovery` to immutable 64-hex IDs; `old_other` lists every
other old candidate ID. Include `quiescence_receipt_sha256` and
`provider_receipt_sha256` from the actual owner receipts, exact immutable PostgreSQL container ID as `postgres_container_id` and actual admin cluster fingerprint as `database_cluster_pin_sha256`. The plan schema is
the explicit `FIELDS` in `production_fresh_cutover.py`; calculate canonical
inventory SHA-256 via `inventory_hash` from owner_route and route plan SHA via
`route_plan_hash` from production_fresh_routes. The provisional maintenance
plan may use the last genuine tested backup receipt, since fencing alone
does not permit a reset. Fields `new_target`, `empty_schema_proof_sha256`,
`restricted_runtime_proof_sha256` **must initially be null**, not fabricated.
Use the same existing database name and OID for both sides. `database_server_pin` is the old read-only TLS authenticated host/port SHA from the owner inventory (not the separately checked admin cluster pin). Hash exact plan
using `fingerprint` in production_fresh_cutover. Keep the journal in root's
0600-only directory (0700 on parent). Define the owner route command:

```sh
routectl() {
  python3 -B scripts/ops/production_fresh_owner_route.py \
    --plan "$PLAN" --journal "$JOURNAL" --inventory "$INVENTORY" \
    --confirm-plan-sha256 "$PLAN_SHA" "$@"
}
routectl --phase fence-old
```

Confirm actual public AND origin 503/Retry-After 30/no-store including
`/billing/webhooks/paystack/`. Old provider requests must retry, not be silently
accepted. Gracefully stop old exact IDs with existing lifecycle primitives:
`production_full_stack_drain.graceful_stop` for scoped background services,
`graceful_stop_verified` for each exact old API/candidate, verifying exact
ID/name/image, disabling restart and sending TERM once. No forced kill. Check
all old writer/periodic restart schedules disabled and actual DB/broker
obligations clear. Do not proceed if an unknown writer remains.

## 2. Final archive and precise reset

In the existing dedicated verified backup resource run
`python scripts/ops/database_archive.py backup /backups`. Record encrypted
archive SHA and owner verified private upload/re-download and restore evidence
using the already-tested recovery procedure; preserve existing schema owner/ACL.
No extra preliminary backup/rehearsal. Owner reclassifies the final test-only
obligation receipt before approval. Run **read-only** inventory:

```sh
admin_sql() {
  /usr/bin/docker --host unix:///var/run/docker.sock exec -i "$PG" sh -ec \
    'exec psql -X -U "${POSTGRES_USER:-postgres}" -d hookstride -v ON_ERROR_STOP=1'
}
python3 -B scripts/ops/render_same_database_legacy_reset.py --mode inventory | admin_sql
```

Use actual returned cluster/catalog/owner OID, verify existing database OID
16384 on this host. Populate final plan and inventory with final fenced backup,
restore, quiescence and exact reset-scope hashes (catalog SHA), retain all
three null fields. Calculate final plan SHA; owner explicitly approves that
exact SHA. The separate journal now seals actual reset authority.

```sh
routectl --phase authorize-reset
routectl --phase assert-reset-authorized
python3 -B scripts/ops/render_same_database_legacy_reset.py --mode reset \
  --cluster-pin "$CLUSTER" --catalog-sha "$CATALOG" --owner-oid "$OWNER_OID" \
  --backup-sha "$BACKUP_SHA" --proof-sha "$PROOF_SHA" \
  --confirm owner-approved-reset-only-exact-hookstride-test-tables-after-restored-backup \
  --fence owner-verified-all-old-ingress-writers-and-restarts-fenced | admin_sql
```

The renderer itself checks exact object allowlist, OID/cluster/catalog/owner,
zero other clients, locks and rechecks; only exact 51 old application tables
are dropped RESTRICT in one transaction. No DROP DATABASE, DROP SCHEMA CASCADE
or role reset. Keep this exact receipt. If execution fails or is interrupted,
remain fenced: do not re-run a partially completed reset, inspect actual
catalog and owner record.

## 3. Fresh schema and restricted Go authority

Use root-only vetted env file with **existing application/schema owner** DB
connection, verified TLS CA mount and actual DB network. No new DB and no
recurring owner connection in Go services.

```sh
docker run --rm --network "$DB_NETWORK" --env-file "$APP_ENV" \
  --mount "type=bind,source=$DB_CA,target=/run/hookstride-db/ca.crt,readonly" \
  "$DJANGO_IMAGE" python manage.py migrate --noinput
docker run --rm --network "$DB_NETWORK" --env-file "$GO_SCHEMA_ENV" \
  --mount "type=bind,source=$DB_CA,target=/run/hookstride-db/ca.crt,readonly" \
  "$GO_IMAGE" init-schema
printf '%s\n' 'SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton;' | admin_sql
sh deploy/go-production/render-fleet-bootstrap.sh hookstride "$GO_TARGET" \
  --create-roles | admin_sql
# owner_sql is the separately authenticated existing same app/schema owner
# connected verify-full to hookstride; never use postgres for schema grants.
sh deploy/go-production/render-fleet-bootstrap.sh hookstride "$GO_TARGET" \
  --precreated-roles | owner_sql
```

Set only API/worker/publisher restricted role passwords privately (psql
\password on corresponding role), no command-line passwords or output; legacy
role stays unused. Check exact current worker image/profile before attesting
compatible delivery login using existing reviewed authority table insertion,
under schema owner, for only `hookstride_prod_go_worker`:
```sql
INSERT INTO hookstride_data.compatible_delivery_logins(login_oid)
SELECT oid FROM pg_roles WHERE rolname='hookstride_prod_go_worker';
```
Use the actual restricted DSNs and same new target UUID. Validate private
topology without printing config:
```sh
docker compose --env-file "$GO_ENV" -f docker-compose.go-production.private.yml \
  config --format json | python3 scripts/ci/check-go-production-compose.py
```

Recheck actual empty Django schema/migrated graph, new singleton target, roles
and no source ledger/revenue records. Record real schema and restricted
bootstrap proof SHA values. Copy final pending plan; fill **only** the three
deferred fields with actual target/real proof hashes. Calculate completed
plan SHA; bind it in the existing journal, never replace earlier identity.
```sh
routectl --phase bind-reset-result
docker compose --env-file "$GO_ENV" -f docker-compose.go-production.private.yml \
  create --no-build
python3 -B scripts/ops/production_fresh_initial_go.py \
  --plan "$PLAN" --journal "$JOURNAL" --seeds "$SEED_IDS" \
  --confirm-plan-sha256 "$PLAN_SHA"
```
Seed IDs JSON contains exact never-started service IDs for `go-api`,
`go-destination-probe`, `go-worker`. The helper creates exact managed peers,
never starts them. Use vetted private gateway/egress (actual network isolation,
TLS and egress rehearsal). Start only exact gateway, egress, managed API and
probe for precommit private checks. Leave worker, beat, recovery stopped.

Prepare exact new Django API slot and three generation background services
with original reviewed host profile, healthy networks, existing root-only
app settings, immutable Django digest, DB CA read-only and private Go bridge.
Managed background names `hookstride-prod-managed-{worker,beat,delivery-recovery}-<rev7>`
and corresponding original Compose project/service labels; preserve original
commands, HostConfig, workdir and profile. For initial provisioning only, use
vetted owner private env files with exact new private origins, not the old
controller clone/update (that assumes an already commissioned fleet):
`HOOKSTRIDE_GO_DASHBOARD_ORIGIN=http://hookstride-prod-managed-go-api-<rev7>:8088`,
`HOOKSTRIDE_GO_DESTINATION_PROBE_ORIGIN=http://hookstride-prod-managed-go-destination-probe-<rev7>:8088`.
Public Go origin remains https://api.hookstride.com. Use restricted publisher
DSN and same UUID; `HOOKSTRIDE_GO_FLEET_WORKER_LOGIN=hookstride_prod_go_worker`,
`HOOKSTRIDE_LEGACY_WEBHOOK_API_ENABLED=0`,
`HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=1`. Keep provider callback signature
verification; old references cannot match new billing ledger. Do not use a
schema-owner Go publisher or change existing role privileges.
The actual per-service host settings come from the verified old profile/new
private topology; do not guess networks/resources/secret values. A fresh
private API requires healthy Django/cache, Go API/probe and exact DB identity.

## 4. Commit and open

```sh
routectl --phase stage-new
routectl --phase authorize-new
```
The authority is fsynced before any new writer starts. Start exactly new
singleton background peers and managed Go worker with vetted restart
policies, then verify actual worker check/refresh and new public route:
```sh
routectl --phase open-new
curl -fsS https://api.hookstride.com/api/v2/health/
```
Verify the API v2 header, owner test signup, exact one Free workspace, normal
periodic config publication, owner test destination, one actual accepted and
received v2 event and stable duplicate ID/counter. No paid purchase. Existing
CLI 1.2 users must explicitly select v2 until next release. Do not advertise
uncommissioned optional APIs. Only restore ordinary timer after reviewed
current controller recognizes exact stock dual runtime, singleton generation
profiles and verified immutable source receipt; otherwise leave timer stopped
and fix forward. Do not restart old image against fresh schema.

## Recovery

Before a reset journal exists, if the final archive fails, remain in maintenance. If old API was stopped, start only its exact private API for read-only identity/health verification (no background or new writer). Use the same provisional plan and `routectl --phase authorize-old-before-reset`, which refuses any existing journal, verifies exact old runtime and new writer fence. Start only old singleton peers and `routectl --phase open-old`. Once reset may have started, independently restore **exact
final old encrypted backup**, same DB/schema/owner/ACL under both fences while
old runtime stays stopped; obtain explicit owner restore authorization. Use
`--phase restore-old-fenced`, then `--phase authorize-old --approve-restored-backup-sha256 "$BACKUP_SHA"`
only after actual restore proof. Start only old exact singleton; `--phase open-old`
validates private and public old health and durable rollback authority.
After durable new commit, never restore old backup or open old routes; use
`--phase refence-new`, fix forward, then re-open new. Unknown status stays
maintenance. Existing ordinary release controller is not a fresh reset tool.

This source/isolated rehearsal does not prove actual production host
provisioning; owner performs steps with real receipts and the exact current
immutable main image. No production reset is run by CI.
