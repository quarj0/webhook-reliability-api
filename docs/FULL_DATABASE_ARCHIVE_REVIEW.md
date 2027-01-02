# Full encrypted database archive (review only)

The existing `database_archive.py backup` and public-only health/heartbeat
remain unchanged. The production Go schema is **not** covered by that legacy
public-only dump. This separate explicit candidate uses the existing operator
image tools, private environment URLs, age recipient and immutable verified
upload helper; it does not create roles, change a timer or perform an upload.

`python scripts/ops/full_database_archive.py create /private/full.dump.age`
creates one encrypted custom archive of **both** `public` and `hookstride_data`
using one exported read-only repeatable-read PostgreSQL snapshot. Raw dumps
are piped straight into age, never saved plaintext during backup. Sequence
counters are PostgreSQL non-MVCC state; their observed value may be ahead of
row data during concurrent writes. This is a logical data/schema backup, not
WAL point-in-time recovery or an automatic failover. The optional separate
`backup /private` operation uses the existing immutable upload and actual
encrypted download hash proof, returns a full scope receipt; it never writes
the old public-only health marker or heartbeat. Actual upload requires the
owner's existing protected storage authorization and separate activation.

Before live use, the owner must review exact grants for the dedicated
`hookstride_backup` login: only USAGE and SELECT in both application schemas
(including sequence SELECT, not USAGE/UPDATE), no inherited/elevated role,
no schema/table/column writes or ownership or grant options to delegate privileges,
no callable SECURITY DEFINER
authority. Existing public-only grants are insufficient. No grants are
applied by these scripts. The source requires exact known schema scope,
all known core tables (all tables in both schemas are dumped), and refuses
unsupported global large objects, event triggers, extensions, foreign tables,
partitions and publications. RLS must never silently filter rows. This candidate permits the existing, separately
authorized exact backup login with BYPASSRLS only after the effective read-only
ACL and role-assumption checks pass; without it, any RLS table causes refusal.
Do not grant new BYPASSRLS or broad roles merely to make backup run. Use direct
hostname-verified TLS (sslmode=verify-full and explicit sslrootcert). Supply
independently verified HOOKSTRIDE_FULL_SOURCE_DATABASE and
HOOKSTRIDE_FULL_SOURCE_SYSTEM_IDENTIFIER. The exact read-only login needs
permission to inspect pg_control_system(), reviewed separately; keep credentials private.

Restore is deliberately a **rehearsal in an isolated separate recovery
instance**, not a production restore command. Create a dedicated restricted
owner/database `hookstride_full_restore_<identifier>` in the isolated
instance, deny all other application CONNECT, do not attach runtime workers,
configure database CONNECTION LIMIT 1, revoke PUBLIC schema access and default
function EXECUTE for that owner, and deny untrusted role membership/assumption.
The isolated instance administrator must not be running competing sessions.
Supply its distinct, independently verified HOOKSTRIDE_FULL_TARGET_SYSTEM_IDENTIFIER
and hostname-verified TLS connection with explicit trusted CA. The exact
owner needs pg_control_system() visibility. Supply its exact
name in `HOOKSTRIDE_FULL_RECOVERY_DATABASE`, private target URL and offline
age identity. Use the trusted original ciphertext digest from the verified
backup receipt:

`python scripts/ops/full_database_archive.py restore /private/full.dump.age --expected-sha256 <trusted-digest>`

The digest is checked while copying only ciphertext into a private temporary
file, so a changed archive cannot masquerade as the reviewed one. Ensure
local encrypted spool disk capacity and appropriately sized private mode-0700
`/run/recovery` tmpfs for the authenticated plaintext archive and generated restore SQL. Set
HOOKSTRIDE_FULL_RECOVERY_MAX_DUMP_BYTES and HOOKSTRIDE_FULL_RECOVERY_MAX_SQL_BYTES
to bounded, capacity-tested byte limits. Each file has a hard size limit and
free-capacity check; insufficient capacity refuses rather than writes to disk. A valid age
recipient alone does not authenticate backup provenance. Both schemas and all
ordinary table data are checked in the encrypted catalog, restored in a
single psql transaction to an empty exclusive target without source ACLs/owners.
The guard then creates the exact empty Go namespace under the restricted
owner (filtered pg_restore omits namespace creation), and restore runs in
the same transaction. The guard and restore run in the same connection with a transaction advisory
lease, exact role/system ID/ACL checks and one-connection staging database; no
other application logins are allowed. A trusted separate superuser must enforce
isolation (superusers can bypass connection limits). No live target is allowed.
The restored table scope is then verified. Source master keys/signing keyring, runtime
role ownership/ACL/defaults, external provider configuration, stable ingress
receipts, actual delivery continuity and a fresh isolated restore rehearsal
remain separate release requirements. Do not serve the restored database or
copy its temporary owner privileges to production.

Native isolated fixture tests use two independently initialized PostgreSQL 18.7
instances with distinct system IDs and separate trusted TLS certificates, migrate
exact Django, initialize actual Go,
create representative durable events/receipts/outbox/grants and a cross-schema
FK, prove a concurrent post-snapshot write in both schemas is excluded from
the encrypted archive, and compare restored row/sequence/function/constraint
fingerprints without exposing contents. Negative cases cover missing grants,
unsafe definer execution, inherited broad role, RLS refusal and authorized
complete RLS backup, wrong digest/identity, same-instance pin, assumable owner,
occupied target and preserving existing public archive tests. No real customer
rows, provider credentials, role grants or production writes are involved.
