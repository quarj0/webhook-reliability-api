# Neon primary and private Supabase backup archives

Status: operator tooling under validation. Production remains on Supabase until
the explicit cutover below. Two connection strings do not establish replication
or automatic failover. Public inbound stays disabled.

The current backup recommendation has moved to private Cloudflare R2 with a
separate Coolify backup resource; use [the current setup guide](COOLIFY_R2_BACKUPS.md)
for that deployment. The migration and recovery checks below remain applicable.
The Supabase Storage section describes the earlier alternative.

The selected design uses one writable Neon primary, Neon's configured recovery
history, and independently encrypted, uniquely named PostgreSQL archives in a
private Supabase Storage bucket. The old Supabase database remains intact during
cutover. Do not delete its project: that would also delete its Storage backups.
These are separate archive filenames, not S3 object versioning or object lock.

## Scope and prerequisites

- Copy Hookstride's complete `public` schema, including users, memberships,
  hashed API keys, projects, destinations, events, idempotency receipts, usage,
  billing, Support history, constraints and sequence state. Provider-managed
  Supabase Auth/Storage/Realtime schemas are not copied to Neon. The checker
  refuses cross-schema foreign keys and partitioned/foreign tables that need
  a separate migration plan.
- Use Supabase direct or **session-mode** connection details, not port 6543.
  Use an **unpooled Neon connection** for preflight, dump and restore. The
  runtime application can use the corresponding pooled Neon endpoint after
  verifying it addresses the same database. Preserve TLS/channel binding.
- The Neon target must be new and empty. The checker and restore refuse any
  occupied public schema; restore has no `--clean` or cascading drop option.
- Keep the current signing keyring and separately recovered copy. Do not
  regenerate receiver keys, wrapping keys, Django secrets or frontend session
  secrets. Keep encrypted writes and plaintext compatibility at `0`.
- Finish deployments before cutover. In Coolify, disable Git-push Auto deploy
  and retain the authenticated, CI-gated deployment workflow. Stop new pushes
  while the maintenance window is active.
- Check that no older stack, external job, admin SQL client or integration
  writes the same production database. Distinct connection hostnames alone
  do not prove distinct databases: pooler and direct URLs can address the same
  Supabase project or Neon endpoint.

## Operator tools

Build `deploy/database/Dockerfile` from the verified application image with
`--build-arg APP_IMAGE=<verified-image>`. This adds PostgreSQL 17 clients, age
and rclone only to an operator image. Do not replace API/worker images with it.
If the source uses a newer PostgreSQL major, first update and validate the
operator client; do not ignore version errors or downgrade the target.
If source and target major versions differ, rehearse that exact version pair
before the maintenance window rather than combining an untested upgrade with
the provider cutover.

Private environment files must be root-owned mode `0600`, outside the checkout.
Enter connection strings through a protected editor or a non-echoing `read -s`
prompt; never put them in chat, command arguments, shell history or CI logs.
Pass them with Docker `--env-file`; do not source the file as shell code.
`bash deploy/database/configure_private_env.sh migration` (and later `backup`)
provides hidden prompts on the private host, creates the corresponding file in
`/root/.config/hookstride/`, and refuses to overwrite an existing file. Do not
run it in CI or paste its input into chat.

The migration environment needs:

```text
HOOKSTRIDE_SOURCE_DATABASE_URL=<Supabase direct/session URL>
HOOKSTRIDE_TARGET_DATABASE_URL=<empty Neon direct URL>
WEBHOOK_SIGNING_KEYS=<complete original JSON from the private recovery copy>
WEBHOOK_SIGNING_ACTIVE_KEY_ID=k1
HOOKSTRIDE_BACKUP_AGE_RECIPIENT=<public age recipient>
HOOKSTRIDE_BACKUP_AGE_IDENTITY_FILE=/run/keys/backup.agekey
```

Generate a separate age identity with `age-keygen --output <private-file>` and
retain an off-host recovery copy. `age-keygen -y <private-file>` returns its
public recipient. This identity is separate from the signing-key wrapping
keyring. The recurring backup job receives the public recipient only.

Run preflight before maintenance:

```sh
python scripts/ops/database_migration_check.py preflight
```

It connects read-only, checks the source, validates recovered signing keys,
rejects pooled migration connections and verifies an empty, compatible target.
It prints counts and booleans, not DSNs, payloads or signing keys.

Also run `scripts/ops/database_inventory.py` with **host** Python, where Docker
is available. It does not need application dependencies or any secret file:

```sh
python3 scripts/ops/database_inventory.py --selected-project jh4whw2f64sh4pha1852cpeb --inspect-project 00gs9wiwos3abeibyfpx8bvn --inspect-project ds5n0bawmcny5clycvggwu7h
```

Require `safe_inventory: true`. It checks the selected API/worker/beat and the
specified older stacks, normalizing provider pooler/direct aliases privately.
Resolve any outside writer or unknown identity before maintenance. It never
stops containers or prints connection strings. It cannot discover external SQL
clients or stacks omitted from its explicitly inspected project list.

## Consistent cutover

1. Record the current revision and database settings privately. Finish all
   deployments, pause other database writers, and stop the **production Coolify
   application**, allowing graceful worker shutdown. Preserve Redis volumes;
   do not reset or delete queues. Pending jobs keep their original event IDs.
   API requests will be unavailable during this maintenance window.
2. Confirm every API, worker and beat using the source is stopped. If delivering
   claims remain, resume/reconcile the old stack and drain it before trying
   again; the final comparison refuses active delivery claims. Do not force
   statuses or erase leases to make the check pass.
3. In the operator container, create the final encrypted archive on a private
   mounted backup directory. Use a new UTC/nonce filename; creation never
   overwrites an existing file:

   ```sh
   python scripts/ops/database_archive.py create /backups/cutover-<UTC>-<nonce>.dump.age
   ```

4. Mount the recovered age identity read-only at `/run/keys/backup.agekey`.
   Supply a private RAM filesystem for restore, for example Docker
   `--tmpfs /run/recovery:rw,noexec,nosuid,mode=0700,uid=10001,gid=10001,size=1g`.
   Size it for the unencrypted archive and the available host memory. Restore
   authenticates the complete archive before any SQL write, skips only the
   default public-schema creation item, and uses one database transaction:

   ```sh
   python scripts/ops/database_archive.py restore /backups/cutover-<UTC>-<nonce>.dump.age
   python scripts/ops/database_migration_check.py compare
   ```

5. Require matching table contents, column definitions, constraints/indexes,
   views, sequence state and recovered original receiver HMAC keys. Physical
   column-number gaps from earlier dropped fields are not logical differences.
   These checks are a checkpoint while writers remain stopped; they do not
   prove quiescence by themselves. Stop and inspect any failure privately.
6. Change production `DATABASE_URL` in Coolify to the verified Neon runtime
   connection for **API, worker, beat, migrate and database-gateway**. Runtime
   availability must be enabled. Keep the existing keyring, strict-read settings,
   production isolation start command, domains and Redis volume.
7. Deploy once. Treat this as the point where Neon can accept new writes.
   Require gateway SQL and production egress PASS lines, actual encrypted/strict
   key counts, HTTP 200 readiness/pipeline checks and an owned signed-delivery
   receipt. Verify login, Support/usage and the CLI without making a purchase.

Before step 7, aborting can restart Supabase unchanged. **After any writes may
have resumed on Neon, do not switch back to the stale Supabase copy.** Stop
writers, preserve Neon and reconcile/copy all newer accepted events, receipts,
payments and usage before a reverse cutover. A connection-string rollback alone
can lose acknowledged work. The tooling never performs that rollback for you.

## Supabase Storage and recurring backups

Create a private bucket, for example `hookstride-backups`, in the existing
Supabase project. Generate a dedicated server-side S3 access key and copy its
endpoint and region privately. Supabase's generated S3 keys bypass RLS and have
access across that project's buckets: do not put them in the frontend, Support,
API or delivery-worker environments. The operator backup environment needs:

```text
HOOKSTRIDE_SOURCE_DATABASE_URL=<Neon direct backup-reader URL>
HOOKSTRIDE_BACKUP_AGE_RECIPIENT=<public age recipient>
HOOKSTRIDE_BACKUP_S3_ENDPOINT=<HTTPS Storage S3 endpoint>
HOOKSTRIDE_BACKUP_S3_REGION=<project region>
HOOKSTRIDE_BACKUP_S3_BUCKET=hookstride-backups
HOOKSTRIDE_BACKUP_S3_ACCESS_KEY_ID=<server-side S3 key ID>
HOOKSTRIDE_BACKUP_S3_SECRET_ACCESS_KEY=<server-side S3 secret>
HOOKSTRIDE_BACKUP_HEARTBEAT_URL=<optional private Better Stack heartbeat URL>
```

Use a separate database reader with the required schema/table/sequence access.
Do not grant application mutation rights merely for backups. RLS must not
silently omit rows; native dump errors fail the backup.

```sh
python scripts/ops/database_archive.py backup /backups
```

Each run creates a unique encrypted archive, uploads without intentional
overwrite, downloads it again to compare SHA-256, and signals the optional
heartbeat only after verification. No plaintext dump is written to disk. The
backup process has neither the age private identity nor the signing keyring.
It does not delete old archives or install a schedule automatically.

Before enabling recurrence, upload a synthetic backup to the actual private
bucket, download it, restore into an isolated empty database and verify the
recovered keyring/signatures. Then repeat for the first real Neon backup.
Record UTC snapshot/backup times, bytes, hashes, restored counts, elapsed recovery
time, observed gaps and the agreed data-loss/recovery objectives. A successful
upload alone does not close the recovery gate.

Choose schedule and retention from the measured archive size and acceptable
data-loss window. The supplied hourly timer is a proposal, not an agreed RPO.
Keep backups for the agreed retention and monitor growth/quota; distinct object
names do not prevent privileged deletion. Verify Neon's actual recovery-history
window as an additional layer. Do not advertise an unmeasured recovery SLA.

Sources: [Neon PostgreSQL migration](https://neon.com/docs/import/migrate-from-postgres),
[Supabase connections](https://supabase.com/docs/guides/database/connecting-to-postgres),
[private buckets](https://supabase.com/docs/guides/storage/buckets/fundamentals),
[S3 credentials](https://supabase.com/docs/guides/storage/s3/authentication),
[S3 capabilities and limits](https://supabase.com/docs/guides/storage/s3/compatibility),
[Coolify deployment controls](https://coolify.io/docs/applications/deployments/automatic-deployments).
