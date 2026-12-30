# Release 2 exact commissioning rehearsal (review only)

This commissioning migration candidate composes the #1206 graph reconciliation
and #1208 legacy defaults onto exact backend-dev
`cf133cccdcd8278d3551d2e9b8e05ba3dcc0a2f9`. Its isolated PostgreSQL 18.7
source matrix starts from latest main `78ba77c7623fb81450b712bd817474b2a7e7926b`
and that exact backend-dev, with populated synthetic fixtures. A separate
serving legacy source rehearsal starts at
`4552257e5bde3a27531fddf874589ad0f4b36532`.

Both histories retain the earlier approved identities. The four forward
default migration files remain byte-for-byte those in #1112. The new parent
pin adds no model migration changes to either earlier fixture baseline.
The 90-migration exact allowlist, 11 legacy-compatible defaults, the
non-superuser database-owner fixture, rollback-by-transaction on blocked
DDL, and protected-branch/offline-synthetic boundaries are unchanged.

The two dedicated workflows run only on this review branch under read-only
repository permissions; they neither fetch private image/backup evidence
nor deploy. Separate hosted tests retain the old application writes and
candidate legacy v1/auth/billing/inbound behavior; this is not evidence
about the actual private bridge image or a restored production database.

## Stop conditions and ordered commissioning

1. **Exact source and image receipts**: Recheck both branch tips and pending
   migration identities on every final candidate. Full main and backend-dev
   diffs are not conflict-free and this draft is not that runtime merge.
   Preserve main's scoped Go admission/rollback guards in the separately
   reviewed runtime integration. Pin the exact current reviewed runtime
   image tuple and the actual serving 4552257 platform configuration ID
   from independently authenticated immutable historical evidence.
2. **Bridge package setup is not deployment**: Verify the private,
   repository-linked package and exact main workflow commit. If absent,
   the separately approved, empty marker publication grants neither
   bridge runtime publication nor eligibility for production admission.
   Then require separately approved immutable bridge publication and
   historical-base/image evidence. No mutable tag or source-only proof.
3. **Restored backup and rollback boundary**: Against a private PG18.7
   restore of the already verified encrypted backup, test both exact
   immutable images, prepared old writes, unchanged schema on abort, lock
   duration, signed delivery and the existing legacy scopes. No writes to
   the live database during rehearsal. Applying a live schema needs a
   distinct pinned host authorization and writer lock. Before schema
   commits, rollback may use the original slot. After schema commits,
   only a forward-compatible legacy bridge/candidate is a valid fallback;
   do not reroute to the original legacy image or restore over new writes.
4. **Private Go and first dual route**: Commission under restricted target
   roles with an exact durable, scoped route/ownership receipt. Preserve
   v1 and legacy provider signing/replay consumers and reject unsafe scopes.
   Exercise real signed ingress, receiver, retry, and verified drain before
   a separately reviewed production traffic transfer. This migration
   rehearsal does not authorize or execute that transfer.

See the exact current main bridge admission runbook and previous issue-specific
history evidence in this checkout; do not substitute current-main CI metadata,
an old image tag, or a successful source-only test for another gate.
