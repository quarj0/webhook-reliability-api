# Private R2 backups managed by Coolify

The current deployment choice is Neon for the primary database, Cloudflare R2
for encrypted backup archives, and a separate Coolify backup resource on the
existing VPS. Use the production Cloudflare account that owns the
`webhook-reliability-api` Worker and `hookstride.com`. No bucket or S3 credential
has been created by this source change, and the live database remains unchanged.

Neon Object Storage is available, but R2 is selected to keep the backup copies
outside the primary database's project/provider. Retain Neon's actual configured
recovery history as an additional layer. This does not create automatic failover.
The [migration runbook](NEON_PRIMARY_SUPABASE_BACKUPS.md) still applies to copying
the currently live Supabase database into Neon and preserving original keys.
Its earlier Supabase Storage destination is replaced by R2 for the current plan.

## R2 setup in the production account

1. Switch the Cloudflare dashboard to the production account and open
   R2 Object Storage. If R2 activation/payment setup is required, the account
   owner must review it in Cloudflare; the agent cannot activate it using the
   currently connected development-account token.
2. Create a private bucket named `hookstride-backups`, using **Standard** storage.
   Keep public development URLs and custom public domains disabled.
3. Generate a dedicated R2 API token with **Object Read & Write**, restricted
   to that bucket. Keep its Access Key ID and Secret Access Key privately.
   Do not use a general Cloudflare account token or the frontend deployment key.
4. Copy the bucket's S3 endpoint. Use the correct jurisdiction-specific endpoint
   if the bucket was created in a jurisdiction. The S3 region is `auto`.

R2 Standard includes a shared account-level free allowance; storage/operation
usage above it is billed. Do not assume a new bucket has its own allowance.
Measure the compressed archive size before agreeing retention. Versioned
filenames and client-side refusal to overwrite are not bucket/object locks.

## Build the operator image

After the operator-tooling production deployment is green, run the reviewed
`deploy/database/bootstrap_operator.sh` in the **server/host terminal** for
production project `jh4whw2f64sh4pha1852cpeb`. It builds the local image
`hookstride-database-ops:verified`, creates the private backup directory with
the correct owner, and generates an age identity only if it is absent. Keep a
separate off-host recovery copy of that identity and the original signing-key
keyring. Never paste either private key into chat.

The bootstrap prints the **public age recipient** used by the backup resource.
It does not copy a database, change `DATABASE_URL` or enable a backup schedule.
The Docker image is local to this host; the backup resource must run on the
same server. `pull_policy: never` prevents trying to pull this private local
image name from a public registry.

## Separate Coolify resource

Create a separate Docker Compose resource in Coolify and use
[the backup Compose file](../deploy/database/coolify-backup.compose.yml). Keep it
separate from the live API/worker resource, so storage credentials and the
database-reader credential are not injected into user-facing services.

Add these runtime variables in **that backup resource only**:

```dotenv
HOOKSTRIDE_SOURCE_DATABASE_URL=<current primary's direct/session backup-reader connection>
HOOKSTRIDE_BACKUP_AGE_RECIPIENT=<public age recipient printed by bootstrap>
HOOKSTRIDE_BACKUP_S3_PROVIDER=Cloudflare
HOOKSTRIDE_BACKUP_S3_ENDPOINT=<copy the production bucket's full S3 endpoint>
HOOKSTRIDE_BACKUP_S3_REGION=auto
HOOKSTRIDE_BACKUP_S3_BUCKET=hookstride-backups
HOOKSTRIDE_BACKUP_S3_ACCESS_KEY_ID=<bucket-scoped R2 Access Key ID>
HOOKSTRIDE_BACKUP_S3_SECRET_ACCESS_KEY=<bucket-scoped R2 Secret Access Key>
HOOKSTRIDE_BACKUP_HEARTBEAT_URL=<optional private Better Stack heartbeat URL>
```

Do not add the age private identity, destination signing-key keyring or target
database URL. Leave production's live `DATABASE_URL` unchanged until the copied
data and recovered signing keys pass the coordinated cutover checks. The backup
resource can protect the current Supabase primary first; after a verified Neon
cutover, update this resource's source to Neon's unpooled backup-reader connection.
An empty Neon database fails the source guard. Require initial recovery acceptance
before enabling scheduling for either primary.

Deploying this resource starts an idle private container, not a backup or an
HTTP service. It has no published port, Docker socket or public domain. Its
Running status does not certify that any backup has succeeded.

Run a manual backup against the current verified primary in the backup resource terminal:

```sh
python scripts/ops/database_archive.py backup /backups
```

Require encrypted creation, successful upload and downloaded-byte verification.
Recover the resulting archive with the separately restored identities into an
isolated empty database and verify original signatures before enabling a
recurring schedule. Record actual backup age and restore duration. The real R2
upload/recovery remains an environment gate until those results exist.

Then add a Coolify Scheduled Task for service `database-backup` running the same
command. An hourly cron (`0 * * * *`) is a proposal; agree the data-loss objective,
retention and storage budget first. Configure the private Better Stack heartbeat
and verify an alert when a disposable test schedule stops. Do not enable both
the Coolify task and the host systemd timer.

No age private identity is needed by the recurring job. It only encrypts and
uploads; recovery is a separate operator-controlled process. Keep the current
Supabase database until the migration and independently recovered R2 backup
have passed. Do not blindly fall back to it after Neon accepts new writes.

Sources: [R2 authentication and bucket-scoped tokens](https://developers.cloudflare.com/r2/api/tokens/),
[Rclone configuration](https://developers.cloudflare.com/r2/examples/rclone/),
[R2 pricing](https://developers.cloudflare.com/r2/pricing/),
[Neon Object Storage](https://neon.com/docs/storage/overview).
