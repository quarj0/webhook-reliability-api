# Clean reset in the existing database — review-only first launch

Owner has explicitly chosen to keep the existing Hookstride database and clear
his test-only application data. This supersedes the distinct-database proposal
in #1274. Do not create a second production database, drop the database, erase
unrelated schemas, alter system catalogs, or assume paid/provider obligations
are clear merely because owner classified test accounts.

Normal rolling Release 2 controller/admission/bridge rules unchanged. This
one-shot reset path is not installed or connected to a real host adapter.
The exact existing database name and OID and server pin must match on both
sides. The reviewed owner runbook must enumerate exact Hookstride application
objects, verify dependencies and protected unrelated objects, encrypted
contemporaneous old backup and isolated exact old-schema restore proof, and
the current immutable main image set. All credentials and bootstrap roles are
separately scoped. Existing application login must not be elevated.

1. Prove actual old provider and broker obligations, owner internal-test
   classification and callback isolation. Stage candidate images and isolated
   schema/readiness rehearsal without writing the old database.
2. Approve the exact immutable plan hash, binding existing name/OID/server,
   exact app reset scope hash, old database backup and restore proof, candidate
   receipt/new target UUID, role/route and quiescence proofs.
3. Under existing writer lock, high-priority public 503+Retry-After fence,
   stop/drain every old API writer, worker, beat, recovery and callback path.
   Recheck real DB/broker obligations and contemporaneous backup proof.
4. Persist and fsync reset-authorized before any destructive operation. The
   actual separately approved owner adapter resets precisely the reviewed
   app objects, migrates clean candidate schema, bootstraps the pinned Go
   roles and proves same DB/OID and protected object integrity. No public or
   ordinary worker writes are allowed through setup. If interrupted, treat
   reset-authorized as potentially destructive even if mutation was partial.
5. Persist schema-reset; verify private candidate DB/role/HTTPS and current
   immutable receipt, stage exact dual route while fenced, commit and resync
   journal before opening only new singleton writer. Final stock dual route
   requires isolated old payment callback and production readiness.
6. Before reset authority, old route restoration requires unchanged backup and
   new writes excluded. Once reset could have occurred, the old binary may
   never restart against new schema. Keep both writers fenced, require exact
   owner restoration authorization and restore verified pre-reset backup
   under the same database identity, verify old data/schema and old private
   readiness, persist rollback-authorized and fsync before old opens.
   If restore or authorization fails, stay in maintenance. After new commit
   or possible new public writes, forward only; never restore old backup
   over new writes. Recovery of already authorized old writer does not
   recheck stale pre-reset contents after legitimate reopened old writes.

The hosted real PostgreSQL existing schema/bootstrap candidate checks remain
unchanged; simulator tests now require same DB/OID, fail-closed partial reset
and restore authority, durable reset/commit/rollback, actual disposable file
writer lease and local responder. The actual owner backup, reset scope, DB
admin role and restore proof is separate from this simulator; passing tests
do not authorize a live schema reset. The ordinary production controller
still refuses initial dual route until real host adapter and owner operation
are reviewed. No production schema, role, route, provider or data is modified
by this PR.
