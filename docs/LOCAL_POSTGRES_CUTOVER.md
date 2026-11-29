# Coolify-managed PostgreSQL 18 production cutover

The target is an existing native Coolify PostgreSQL 18 resource. Do not start a
second PostgreSQL container or replace its volume. Production remains on the
source until a separate approved maintenance window. The Go staging database
is out of scope. No database port should be published.

## Preflight

- Verify resource version, private access, TLS, persistent mount at
  /var/lib/postgresql, durability settings, effective resource limits and
  non-superuser application role. The target must be empty.
- Verify the existing network name and database DNS name from Docker and the
  Coolify internal URL. Connect from a disposable client on the coolify network
  with the application role, SSL mode verify-full and the public CA certificate
  /data/coolify/ssl/coolify-ca.crt. Require hostname verification; do not weaken
  TLS to work around certificate mismatch. Do not share credentials.
- The coolify destination network is shared by other resources, not a
  dedicated database-only network. Retain authentication and TLS, verify no
  host port binding, and consider a separately managed restricted destination
  if stronger lateral isolation is required. The isolated delivery worker must
  never join the coolify network directly; only its fixed-target gateway does.
- Check source extensions and all dependencies in the application public schema.
  Do not assume provider-managed extensions are required or portable.
- Build the updated operator image with PostgreSQL 18 clients from the official
  PGDG repository. Verify pg_dump and pg_restore versions. Keep the existing
  age identity and R2 backup schedule unchanged. Store secrets only in
  root-protected env files. An existing operator image must be rebuilt before
  using it against PostgreSQL 18.
- Run the latency baseline using the operator image from the same VPS, with
  access to both the source and target. Mount the public CA at
  /run/hookstride-db/ca.crt. Use the target's actual DNS name in the DSN with
  sslmode=verify-full&sslrootcert=/run/hookstride-db/ca.crt.
  Run python -m scripts.ops.database_latency and database_migration_check preflight.
  Rehearse encrypted logical restore from 17 into a separate empty 18 database,
  and compare rows, schema, sequences and original signing keys. Do not
  populate the final target during rehearsal or overwrite an occupied schema.
- Inventory every source writer including delivery-recovery and scheduled
  jobs. Confirm separate backups and original signing-key recovery. Pause
  automatic deployment and complete all pending deployments before cutover.

## Approved maintenance window

1. Quiesce all source writers, including API, worker, beat and delivery recovery.
   Preserve Redis volume and queues. Resolve outstanding delivery claims without
   forcing statuses or deleting leases.
2. Make the final encrypted archive, restore to the empty target and run
   database_migration_check compare while writers remain stopped. Existing
   migration/backup tools and constraints in NEON_PRIMARY_SUPABASE_BACKUPS.md
   apply, using the verified local target instead of Neon. Cross-major schema
   definition differences must be reviewed, not silently skipped.
3. Keep docker-compose.coolify.yml in the same application and Compose project.
   Set HOOKSTRIDE_DB_NETWORK_NAME=coolify, HOOKSTRIDE_DB_NETWORK_EXTERNAL=true,
   and HOOKSTRIDE_DB_CA_PATH=/data/coolify/ssl/coolify-ca.crt in Coolify.
   Other deployments can use the default project-scoped bridge and Linux host
   CA bundle without the local DB settings. Verify the exact existing Redis mount is retained (including
   Coolify's generated volume name), the worker remains isolated, and only
   API, migrate, beat, delivery recovery and the DB gateway join the destination
   network. Mount the public CA read-only; do not mount the CA private key.
4. Change DATABASE_URL privately to the verified target DSN, set
   WEBHOOK_DATABASE_IDLE_MODE=0 and deploy the verified revision once.
   Check gateway SQL/TLS, worker isolation and current readiness/pipeline.
   Verify account, usage and an owned authorized delivery.
5. Switch the backup resource using coolify-backup.local-primary.compose.yml
   and a dedicated backup reader. Disable the existing Supabase-to-Neon
   synchronization task before switching (do not overwrite Supabase). Replace
   the scheduled `database_sync.py daily` command, which requires a Supabase
   source, with `python scripts/ops/database_sync.py archive-daily`.
   This standalone mode performs no refresh or target connection. It holds the
   existing backup lock, creates and verifies the encrypted remote archive,
   then reuses seven-day local retention: only aged regular archives with
   independently verified matching remote bytes are removed. Unverified copies
   are retained; monitor disk capacity and cleanup failures.
   Keep only the intended daily schedule; do not run both tasks. Verify a
   manual encrypted R2 upload, download and independent restore against the
   new primary, then enable the replacement schedule and verify its first run.

Before new writes, restarting the untouched source is possible. After new
writes, never revert to a stale source: stop and reconcile all new data first.
Retain the original source and encrypted archives. A single VPS does not
provide HA or off-host WAL/PITR; daily backups alone can lose up to a day of
acknowledged writes.

The latency probe measures serial SELECT 1 and connection setup, not durable
write latency or end-to-end delivery. No performance improvement is guaranteed.
