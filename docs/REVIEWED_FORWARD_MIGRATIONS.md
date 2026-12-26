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
