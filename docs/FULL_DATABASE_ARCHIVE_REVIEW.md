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
no schema/table/column writes or ownership, no callable SECURITY DEFINER
authority. Existing public-only grants are insufficient. No grants are
applied by these scripts. The source requires exact known schema scope,
all known core tables (all tables in both schemas are dumped), and refuses
unsupported global large objects, event triggers, extensions, foreign tables,
partitions and publications. RLS cannot be silently bypassed or filtered:
if the read-only role cannot observe every row, stop and review a separate
least-privilege backup strategy. Never grant BYPASSRLS or a broad runtime role
just to make a routine backup pass. Read connection uses the existing TLS
boundary; keep provider credentials server-only and do not print them.

Restore is deliberately a **rehearsal in an isolated separate recovery
instance**, not a production restore command. Create a dedicated restricted
owner/database `hookstride_full_restore_<identifier>` in the isolated
instance, deny all other application CONNECT, do not attach runtime workers,
and revoke PUBLIC default function EXECUTE for that owner. Supply its exact
name in `HOOKSTRIDE_FULL_RECOVERY_DATABASE`, private target URL and offline
age identity. Use the trusted original ciphertext digest from the verified
backup receipt:

`python scripts/ops/full_database_archive.py restore /private/full.dump.age --expected-sha256 <trusted-digest>`

The digest is checked while copying only ciphertext into a private temporary
file, so a changed archive cannot masquerade as the reviewed one. Ensure
local encrypted spool disk capacity and appropriately sized private mode-0700
`/run/recovery` tmpfs for the authenticated plaintext archive. A valid age
recipient alone does not authenticate backup provenance. Both schemas and all
ordinary table data are checked in the encrypted catalog, restored in a
single transaction to an empty exclusive target without source ACLs/owners,
then table scope is verified. Source master keys/signing keyring, runtime
role ownership/ACL/defaults, external provider configuration, stable ingress
receipts, actual delivery continuity and a fresh isolated restore rehearsal
remain separate release requirements. Do not serve the restored database or
copy its temporary owner privileges to production.

Native isolated fixture tests migrate exact Django, initialize actual Go,
create representative durable events/receipts/outbox/grants and a cross-schema
FK, prove a concurrent post-snapshot write in both schemas is excluded from
the encrypted archive, and compare restored row/sequence/function/constraint
fingerprints without exposing contents. Negative cases cover missing grants,
unsafe definer execution, inherited broad role, RLS, wrong digest/identity,
occupied target and preserving existing public archive tests. No real customer
rows, provider credentials, role grants or production writes are involved.
