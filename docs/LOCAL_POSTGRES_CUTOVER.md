# Private VPS PostgreSQL primary — proposed cutover

The existing production deployment and Supabase remain unchanged until explicit operator approval.
This plan is for the current Django public schema only. The isolated Go staging database stays separate.

## Prepare and benchmark

1. Restore normal VPS access. Check running containers, free memory/disk, Docker networks and recent backup results.
2. In the existing verified operator environment, run `python -m scripts.ops.database_latency --source-only` with the existing private source DSN. Record PostgreSQL major and round-trip baseline. PostgreSQL 17 is the candidate; stop if the source major is newer. Pin a reviewed image digest before production use.
3. From a reviewed checkout on the VPS, run `sudo bash deploy/database/prepare_local_primary.sh --prepare-empty-primary`. This creates a dedicated internal network, persistent external volume, server certificate and root-only credential files. It refuses existing names/files. No database is started. Keep CA private key off-host; distribute only the public CA certificate.
4. Start the empty resource independently of the application:

   ```sh
   sudo docker compose --env-file /root/.config/hookstride/local-primary.env \
     -p hookstride-local-primary -f deploy/database/local-primary.compose.yml up -d
   ```

   No port is published. The target DSN is in `/root/.config/hookstride/local-primary-dsn.env`; do not print or paste it into chat. Use the same private network for operator containers and mount `/etc/hookstride/postgres/ca.crt` at `/run/hookstride-db/ca.crt` read-only. Use TLS verify-full. The worker will still use its existing fixed-target gateway.
5. Configure the existing migration env file privately with source/target DSNs, recovered original signing keys and public age recipient. Attach operator container to the private network and also an ordinary uplink for Supabase/R2 access (a container on the internal network alone cannot reach Supabase). Run preflight and latency comparison. Do not use the source application secrets as the target password.
6. Rehearse encrypted dump/restore in a separate empty disposable database and verify the recovery process. A rehearsal may not populate the final empty target. Confirm original signing keys and current R2 backup restoration. See NEON_PRIMARY_SUPABASE_BACKUPS.md for existing migration commands and constraints; replace Neon with the local target.

## Cutover (manual approval only)

- Finish deployments and disable automatic deploys temporarily. Stop every production writer including API, worker, beat, delivery recovery and any external writers. Preserve Redis volume and pending work. Verify no delivering claims remain.
- Create final encrypted archive, restore it to the still-empty target and run database_migration_check compare. Require full row/schema/sequence/signing-key match. Do not proceed on a failed comparison.
- Select docker-compose.coolify.local-db.yml in the same existing Coolify application, preserving the Compose project and Redis volume. Verify the resolved configuration and existing isolation hook before switching DATABASE_URL. The candidate file only changes private network membership and public CA mounts; do not attach the worker directly to the DB network.
- Set DATABASE_URL privately from the target credential file (remove the environment variable name prefix), WEBHOOK_DATABASE_IDLE_MODE=0, preserve all original encryption keys and secrets. Deploy the verified revision once. Validate TLS through gateway, worker isolation, health/readiness/pipeline and an owned real delivery.
- The backup resource has a separate local-primary Compose candidate with CA mount and database network. Switch its source only after verified cutover; use a dedicated read-only backup role and verify a new R2 backup and independent restore. Keep existing schedule; agree recovery objectives, and monitor disk, WAL, certificate expiry and resource pressure.

Before new writes, abort by restarting the untouched source. After new writes, never switch to the stale source without quiescing and reconciling new data. Retain Supabase and encrypted off-host archives. A single VPS is not high availability; daily dumps alone can lose up to a day of writes. Plan off-host WAL/PITR separately.

The latency probe measures serial SELECT 1 round trips and one connection setup, not end-to-end delivery or durable writes. Compare the same host, workload and database path, including gateway where applicable. No numerical performance improvement is guaranteed.
