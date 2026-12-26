# Reviewed forward schema plans

Ordinary production rollout still automatically accepts only atomic additions
of unconstrained nullable scalar columns with no defaults. The permanent
controller does not run arbitrary Django migrations or automatically reverse
schema changes.

For a more complex, backward-compatible forward expansion, first review the
exact migration sources, immutable candidate and currently serving release.
Rehearse the complete forward chain on a disposable PostgreSQL database
restored from the serving schema, with representative old-version writes
before/after DDL, candidate writes, rollback compatibility and exact constraints.
No production reset or generic approval is implied.

Only after those checks and explicit owner approval, place these two protected
root-owned regular files (mode 0600, no symlinks or hardlinks) in the existing
controller configuration directory:

- `reviewed-forward-migration.json`: exact schema-version-1 manifest,
  `old_revision`, `candidate_revision`, `database`,
  `compatibility_proof_sha256`, and ordered `migrations`. Each entry must be
  `app`, `name`, `blob_sha` (exact candidate Git tree blob),
  `source_sha256` (the actual migration source bytes), and ordered
  `operations` (exact Django operation class names).
- `reviewed-forward-migration-proof.json`: the actual reviewed compatibility
  evidence receipt. Its raw bytes must match the SHA-256 in the manifest.
  Exact fields: `schema_version` (1), `old_revision`, `candidate_revision`,
  `database`, `migration_entries_sha256` (SHA-256 of the canonical JSON ordered
  migration entries), and `rehearsal_receipts` (one to sixteen unique SHA-256
  identities of the actual reviewed evidence receipts). The host checks these
  match the manifest's release, database and entry list. A digest is only an
  identity binding; it does not substitute for review or turn an unsafe
  migration into a compatible one.

Install the independently reviewed compatible host controller before the
candidate rollout. It binds the manifest to the exact current live and
candidate revisions and to exact newly added regular migration files in the
candidate Git tree. It never accepts a candidate-supplied manifest or wildcard.
A stale manifest for a different candidate cannot authorize later migrations.
The immutable candidate's schema command checks the exact pending migration
order, source SHA-256 and operation classes; the inspected apply fingerprint
binds the manifest as well as the database and migration names.

The reviewed path only admits the exact listed model creation, field addition,
choices-only AlterField, built-in CHECK/unique constraints and indexes, or
explicitly reviewed RunPython source. This does **not** authorize generic
RunPython, RunSQL, destructive/rename operations, historical migration
rewrites, backwards migrations, non-atomic migrations, or unreviewed data
changes. The existing advisory transaction lock, lock timeout, statement
timeout and immutable runtime checks remain mandatory.

If a new constraint or new references could make previous code reject or
mis-handle writes, first deploy compatible code/schema with behavior still
preserving the old writer contract, then enable the new behavior in a later
reviewed release. This is a rollout compatibility phase, not a customer-facing
feature switch. Do not restore an earlier database after new writes or claim
rollback safety without actual mixed-version evidence.

The disposable test's synthetic manifest and proof are solely fixtures and
must never be used on production.

The separately audited immutable `ingress.0012_legacy_overlap_defaults` node
may add literal `db_default=False` to `IncomingSource.go_managed` only where
the old BooleanField already has application `default=False`, no DB default,
and every other field property stays identical. Its exact SHA256 is pinned in
the command as well as the owner manifest. No generic default changes are
permitted. The hosted isolated fixture applies only that exact node through
the manifest, verifies old ORM inserts and a raw omitted-column insert, and
requires ordinary automatic and wrong-source refusal. No compatibility node
is added to this controller-only source branch.

## Exact initial webhooks CHECK replacements

The eligible ordinary operation set still does not include generic removal.
Four immutable source nodes are pinned by both Git blob and SHA256, exact
ordered operation sequence, model, constraint name and historical CHECK state:
`0021_scoped_event_key_issuance`, `0024_polling_destination_transport`,
`0025_scoped_project_key_issuance` and `0026_scoped_project_resource_keys`.
Only the complete initial chain is accepted, under the same owner-reviewed
manifest. The initial actual PostgreSQL `scopes IS NULL` and HTTP-only CHECK
definitions must match the legacy catalog; apply holds the two exact tables
under the existing lock timeout and advisory lease before checking again.
After apply (and on recorded empty-plan inspection), pin the exact PostgreSQL
18.7 `pg_get_constraintdef`, `pg_get_triggerdef`, and `pg_get_functiondef`
definitions with search path fixed to `pg_catalog`, then restore the original
path. Require the exact validated replacement CHECKs, old CHECK absence,
normal enabled immutable scope/transport triggers with matching table-owner
functions, and exact canonical scope validator definition and behavior.
Same-name permissive CHECKs, enabled no-op functions, changed firing columns,
weakened validators and disabled triggers all fail closed; any PostgreSQL
catalog rendering/version drift needs a new reviewed proof.
An unknown or partial chain, changed source/state/catalog, unexpected
constraint, or missing/disabled trigger fails closed. No generic removal,
reverse migration, new runtime privilege, scoped key or polling activation is
authorized. The immutable `webhooks.0021_legacy_overlap_defaults` may add
literal integer DB default zero to `UsageMonthly.go_events_ingested` only
when its exact source hash, existing int zero application default, absent DB
default and all other deconstructed field properties match.

The dedicated GitHub-hosted PG18.7 rehearsal uses the exact old main source
and eight independently reviewable #1308 migration blobs in separate
disposable checkouts. It applies them through the real manifest command,
proves old runtime legacy key/HTTP/usage behavior and no scoped issuance,
tests the exact catalog and immutable CHECKs, and rejects deliberate prior
CHECK drift plus same-name permissive CHECKs, no-op function, changed trigger
firing columns, weakened validator and disabled trigger drift after apply. These are synthetic test-only
receipts; the eventual live active/candidate revision, exact protected owner
manifest and actual compatibility evidence remain mandatory. No migration
files are added to this controller-only branch.
