# One-time same-existing-database clean test reset — review only

The owner explicitly chooses to keep the existing hookstride production
database and clean his own test accounts/data for Release 2. Do not create
a second production database, drop the current database, change provider
or wipe unrelated objects. Ordinary rolling-release guards remain
unchanged; the private legacy overlap bridge is not needed because old and
new application writers will never overlap this deliberate reset.

## Exact observed preflight and scope

Owner read-only evidence: old live Django image/revision 4552257, existing
DB hookstride OID 16384, PostgreSQL cluster fingerprint
ba798af17c4d9662e32fec7442c51142dda5af8083513add3a626379fe29dcff.
The catalog showed only public application objects (51 tables, 19 sequences,
199 indexes), about 17 MB database and 145 GiB available existing PostgreSQL
disk. Old live app role is non-elevated. Existing PostgreSQL admin is
directly authenticated and can create roles; no need for elevated app role
or more paid infrastructure. The owner confirms all legacy accounts/charges
are his tests and waives those test entitlements; do not initiate refunds,
charges, cancellations or other provider mutations. Preserve the verified
legacy backup. Paystack status, callback replay and unknown old references
must not grant new credits on the rebuilt database.

The statically enumerated 51 table and 19 sequence names originate in the
exact archived 4552257 Django migration graph, not a prefix wildcard.
The shared renderer guard verifies physical exact tables/sequences, sequence
ownership, 199 table-owned indexes, 102 implicit row/array types (no standalone
types), 52 applied migration identities/digest, no unrelated user schemas
or public routines/extensions/triggers/policies/Go roles and no database DDL
event triggers, and one exact
nonprivileged application owner. The actual owner-installed legacy security
profile additionally requires the exact observed 27 named tables with RLS
enabled, none FORCE, and zero policies; a bare archived migration fixture has
zero RLS tables and is not accepted as the live reset scope. Neither inventory
nor reset disables or changes RLS/roles/policies; the fixed atomic table drop
removes only the owner-approved legacy application tables after the same
catalog hash has been rechecked under lock. Unexpected objects, wrong RLS
names (even with the same count), FORCE or added policies refuse.
It reports stable logical catalog SHA (column order, definitions, constraints,
indexes, ownership/ACLs) and owner OID without rows/credentials/signing keys.
Privately review any explicit ACLs; existing protected backup-reader grants
must not disappear. The expected OID and system hash protect against a
similarly named database on another server.

Render inventory from an immutable independently reviewed source:

    python3 -B scripts/ops/render_same_database_legacy_reset.py --mode inventory

Stream SQL to actual already-authorized PostgreSQL admin on the existing
server, using psql -X -v ON_ERROR_STOP=1 -d hookstride. Inventory changes
nothing. Compare output with prior owner cluster pin and scope; save
catalog SHA and app object owner OID privately. No role/grant/owner change.

## Minimal final sequence (after reviewed exact candidate is ready)

1. Verify exact current main receipt and private candidate readiness; keep
   live old stack serving until specifically approved maintenance window.
   Existing shared production route/deployment lock and durable one-shot
   reset journal must fence with retryable 503. Stop/disable automatic old
   controller/Coolify restarts, public/private intake, checkout and provider
   callback writes. Gracefully drain scheduler, recovery, workers,
   active/reserved/scheduled Celery tasks and exact Redis queues; stop every
   stale candidate/legacy writer. No queue purge, forced kill, arbitrary
   container removal or backup-config edit. Recheck actual DB/session/queue
   aggregate after last writer stops; never restart old runtime against
   cleaned schema.
2. **Use existing tested encrypted backup/recovery**, not a new backup
   architecture. Owner already exercised restoration and receiver-key
   recovery. Retain actual verified recovery receipt and protected key
   material. Take final current encrypted archive after writer fence
   using existing protected mechanism, unique archive/checksum and no
   plaintext dump/log. Retain exact old owner/schema/default/table and
   sequence ACL information in protected backup/recovery plan. Portable
   built-in database_archive strips owner/ACL on create/restore by
   design; for same-DB rollback use the already verified owner-preserving
   recovery path, or privately preserve and restore actual owner/ACLs
   explicitly. Do not claim portable archive alone restores grants.
   No redundant preliminary backup or independent new recovery
   architecture is requested. Keep prior archive and final receipt.
3. Only after exact candidate, final capture, tested rollback and actual
   writer fence are confirmed, obtain separate explicit owner approval for
   generated reset. Renderer requires pinned cluster/catalog hashes, old
   object owner OID, actual final encrypted backup SHA and retained tested
   recovery receipt SHA, plus two explicit reviewed confirmation strings.
   These input hashes are **operator evidence**, not standalone
   authentication of files or permission to bypass writer fence. The
   operator must cross-check real protected receipt, archive and owner/ACL
   recovery plan first. The renderer never connects to database. Under
   same maintenance lease, SQL begins one transaction, verifies old DB
   OID/system identity/direct admin, exact old migration graph and catalog,
   zero other DB client sessions/prepared transactions/subscriptions/logical
   slots, locks only fixed 51 tables ACCESS EXCLUSIVE, rechecks all guards,
   then drops only those tables with RESTRICT. Indexes/sequences/implicit
   types owned by those tables disappear atomically; any outside dependency
   refuses. Existing DB OID, public schema ownership/ACL and unrelated
   cluster roles remain unchanged. Require successful COMMIT and actual
   empty scoped catalog before marking reset complete.
4. Rebuild exact reviewed Django migration baseline as existing restricted
   schema owner, or separately reviewed new dedicated owner as required by
   candidate contract. Production publisher requires current_user =
   session_user = public table owner: never elevate it or introduce broad
   runtime grants. Preserve protected backup-reader access, enforce old
   runtime credential/route fence and fresh signing/session/token
   namespace. Initialize empty Go schema with exact new target UUID and
   reviewed restricted four-role bootstrap; admin creates only expected
   null-password roles using existing split renderer after schema
   prerequisites. Owner installs scoped authority and verifies compatible
   worker role before Go work. Privately activate credentials via existing
   owner-controlled secure mechanism only after reviewed scope/approval.
5. Start exact Django/Go candidate privately, not old binary. Verify v1/v2
   readiness, old-cookie/key/signature/reference rejection, late old
   Paystack callback unknown-reference behavior with no real new external
   delivery/charge. Confirm new sign-in, scoped project grant and safe
   synthetic delivery before public opening. Promote using reviewed route
   coordinator under same lock. Re-enable ordinary reviewed controller
   only after initial authority and exact live health/delivery proof.

## Rollback

Before reset commits, SQL transaction can abort without old data loss.
After reset commits, old binary is not compatible with reset schema.
Before any new public write or external effect, independently approved
recovery may stop candidate, clear only reviewed candidate objects under
maintenance, authenticate and restore exact protected final archive into
same empty database via existing tested single-transaction recovery
(preserve old ownership/grants/receiver keys/runtime config), verify
restored original and only then restore original route. After public
reopening or uncertain external effects, remain fenced and repair forward
or explicitly reconcile; never blindly restore old snapshot over new work.

The synthetic actual test uses an isolated disposable PostgreSQL 18.7
and archived 4552257 schema, not production: exact extra-table refusal,
51-table RESTRICT transaction, same DB OID, exact observed RLS profiles and
negative mismatched names/FORCE/policy cases, original logical catalog and
full custom owner/ACL restoration. This is code proof only, not repeat or
replacement of owner's existing backup/recovery proof, and not permission
to execute actual cleanup, migrate, activate or deploy.
