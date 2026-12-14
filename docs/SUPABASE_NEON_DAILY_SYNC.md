# Daily Supabase primary to Neon recovery refresh

Production is Supabase (PostgreSQL 17); Neon (PostgreSQL 18) is a dedicated
recovery database, not an application-serving database. R2 archives are
created from Supabase. This supersedes the earlier proposed migration direction.

Keep the schedule disabled until the original production data is confirmed,
both databases are independently protected, the recovery target is verified
not to serve any applications, and a rollback rehearsal and actual restore
have passed. Disable public data APIs on a dedicated recovery project.

In the separate backup resource only, retain the existing R2 configuration
and Supabase reader URL. Add:

```dotenv
HOOKSTRIDE_NEON_SYNC_URL=<Neon direct recovery owner URL>
HOOKSTRIDE_SYNC_SOURCE_PROJECT=<Supabase production project reference>
HOOKSTRIDE_SYNC_TARGET_HOST=<exact unpooled Neon recovery hostname>
HOOKSTRIDE_SYNC_TARGET_DATABASE=<exact Neon recovery database name>
HOOKSTRIDE_SYNC_TARGET_DEDICATED=0
```

Do not change the production DATABASE_URL. Credentials must remain private.
Use a dedicated Neon recovery branch/database and preserve a pre-refresh
snapshot. The explicit dedicated flag does not prove exclusivity; the operator
must verify all clients and exclude any other writers. The sync command refuses
empty production users/projects, mismatched schemas, unsupported triggers,
nondeferrable foreign keys and unsupported sequences. A schema migration on
production requires separately migrating the recovery schema before resuming.

Rebuild the operator image from the reviewed revision using bootstrap_operator.sh
and redeploy only the backup resource as needed. No automatic job runs at startup.

```sh
python scripts/ops/database_sync.py check
```

After confirming exclusive recovery ownership and preserving both databases,
set HOOKSTRIDE_SYNC_TARGET_DEDICATED=1. Rehearse first:

```sh
python scripts/ops/database_sync.py rehearse
```

Rehearsal locks and writes to the recovery target inside a transaction, then
rolls back. It is not read-only on the target; never run against a live target.
Confirm the target is unchanged. Source uses a repeatable-read, read-only
snapshot. The apply operation replaces the target application tables (including
deletions), checks foreign keys and row fingerprints, and transactionally
restarts owned sequences above copied IDs. Sequence counters on the live source
are not MVCC snapshots; the goal is safe future allocation, not equality.
Only PostgreSQL public application tables are copied, not provider roles,
extensions, managed schemas or infrastructure settings.

After review and successful rehearsal, run daily manually:

```sh
python scripts/ops/database_sync.py daily
```

This commits a verified recovery copy, then creates a separate encrypted R2
archive from Supabase and verifies its downloaded bytes. The two snapshots may
differ slightly because production remains writable. If R2 fails after the
copy commits, the recovery copy remains valid but the job fails. If sync fails,
the daily job stops; take a separate manual R2 archive of production and
investigate before resuming. A success heartbeat is emitted only after both
operations pass. Do not run overlapping manual jobs.

After isolated restore verification, configure one Coolify scheduled task for
database-backup at 00:00 UTC: `0 0 * * *`, command as above. Configure a 24-hour
Better Stack heartbeat with suitable grace, verify alerts, and apply agreed
retention only after a recoverable archive exists. No automatic failover.

## Local retention

The daily command also checks local encrypted archives older than seven days,
after a verified R2 upload and successful configured heartbeat. It retains the
current archive, ignores unrelated files and symbolic links, and deletes an
eligible local archive only when a fresh download from R2 matches its SHA-256
digest. Missing or unverifiable remote copies are retained and counted in
`local_cleanup.retained_unverified`. Investigate nonzero counts. No R2 objects
are deleted by this command; the bucket lifecycle handles remote retention.
No additional scheduled task or configuration is required.
