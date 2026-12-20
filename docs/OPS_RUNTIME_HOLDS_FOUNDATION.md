# Ops delivery hold foundation

This additive Django worker change stops new delivery claims and recovery
wakeups for a workspace or destination with a scoped runtime-hold row. It
does not change account or destination activation, project ownership, event
rows, retry schedules, quota, or alert state. Removing the row makes the
original work eligible for ordinary recovery again, subject to existing
lease, retry, and publication cooldowns.

The guarded Ops endpoints can write holds only when a verified Django-only
deployment explicitly enables them. A claim that already acquired a lease
can still send or record a result. This is not a cross-runtime barrier and
Go-authoritative workspaces are refused.

For a coordinated Django-only rollout, apply the migration and upgrade all
claim and recovery workers before enabling the API. Workspace suspension
separately disables workspace access while retaining the held backlog. A
destination hold preserves acceptance and prevents new claims; removing it
does not override independently disabled destinations.

## Before exposing Ops suspend/restore or safety pause/resume

- Use a versioned, audited, idempotent control-plane operation with exact
  workspace, project, destination and environment scope. Bind the requested
  scope to server records and the pinned Go authority, not customer input.
- Coordinate with Django admission/cutover and the existing Go publisher,
  using the currently configured role and deployment epoch. Do not reuse
  Django `is_active` as a queue hold: its worker handles disabled rows as
  terminal failures. Do not clear a Go authority epoch or toggle a Go
  project's `active` flag to hold delivery: that flag also controls whether
  credentials can admit traffic and can be overwritten by the publisher.
- For a Go-authoritative workspace, preserve the draft claim/permit authority
  guards while adding scope-specific eligibility to Go's transactional
  claims, final dispatch permits, and fleet wakeups. Project/destination
  holds need their own state, separate from provisioning and metering. Use
  Get/compare-version/apply against the pinned target with a durable receipt;
  do not grant the HTTP app broader fleet DB permissions.
- Define in-flight semantics explicitly. To report a fully stopped state
  instead of merely a requested hold, confirm both runtimes acknowledge
  the fence and no already-issued dispatch can start. An HTTP request
  already sent cannot be recalled. Cover the concurrent hold-claim,
  projected-generation mismatch, worker restart and lost-ack cases.
- Stage the additive Django migration and upgrade all claim/recovery
  workers before ever creating hold rows. A mixed-version worker can still
  ignore the fence; rollback must drain or otherwise preserve the hold.
- Validate the exact deployment and both runtime authority paths with a
  disposable staging workspace and receiver. Until then the Ops UI must
  not claim that either suspension or safety pause has been applied.

## Disposable Go projection rehearsal

`dataplane/ops_delivery_hold_projection_draft.sql` defines a versioned,
project-scoped hold intent and an exact-epoch worker observation. The
publisher is bound to the project's configured publisher login and the
database's workspace-to-project mapping. A worker must authenticate as the
project's commissioned delivery login and use its pinned epoch. Neither
function is executable by PUBLIC, and callers need no table grants.

The first command must hold, and a release requires the current version.
Repeating the exact latest publication returns its existing version; stale or
changed commands fail. A new authority epoch must reaffirm the existing
state before changing it and does not inherit the old observation. Only one
worker observation is recorded. An observation is not evidence that every
replica has stopped or drained.

The same disposable SQL installs two acquisition guards. A committed hold
prevents fresh outbox leases and new destination permits, including for a
lease acquired just before the hold. An older projection epoch also blocks
acquisitions until reaffirmed. Results, lease clearing, and deletion still use
the original authority rules. Work with a permit committed before the hold is
already authorized and can still start or finish HTTP; there is no claim that
all traffic has stopped. The guards use the existing project authority row to
serialize a concurrent publication and acquisition; they refuse commissioned
acquisitions under a stale transaction snapshot mode.

Nothing is installed by application startup and neither caller is wired.
Rehearse only in an empty disposable database:
`psql -X -v ON_ERROR_STOP=1 -f dataplane/ops_delivery_hold_projection_rehearsal.sql`.
Before enabling: bind receipts to the trusted publisher, require and attest
the final-permit path on every authorized worker (older/configured workers can
bypass permit acquisition), and prove destination-level scope, fleet-wide
suspension, and rollout/rollback. The current operator API still refuses Go
hold actions. The guards are not a replacement for the existing epoch/login
commissioning rules.

For a disposable, pinned worker, `HOOKSTRIDE_GO_REQUIRE_OPS_HOLD_WORKER=1`
makes startup fail unless the worker uses a final dispatch permit, the
project and destination guards are present and enabled, and the worker
has permission to use the destination candidate filter. The worker keeps its existing
login/epoch checks and requires no additional table access. The unset or
`0` value preserves current deployments. This only verifies the starting
process: it does not prove older workers have drained, does not auto-enable
anything, and does not permit a rollback that removes guards while an
active worker is relying on them.

## Ops destination intent

The existing destination pause endpoint can persist a Go pause request only
when `HOOKSTRIDE_OPS_GO_HOLD_REQUESTS_ENABLED` is explicitly on. It checks
supervisor authorization and exact locked workspace/project/destination,
then binds the request to the current open Go allocation, its target ID and
epoch, and the Django handoff marker. A reused ID cannot change actor, scope
or reason; a second request for the same destination is rejected.

The initial response is HTTP 202 with `status: pending`, `applied: false`,
and no hold version. Recording an intent changes no account, destination,
or queue state. A resume requires the exact most recent confirmed pause
version; workspace suspension is not offered on this path. Keep the flag off until the dedicated publisher and commissioned fleet have
passed rollout and rollback verification. A project-level fence cannot
stand in for a per-destination action.

## Disposable destination fence and receipt

`dataplane/ops_destination_hold_draft.sql` is an independent destination
pause. The configured publisher must match the fleet target, Production
workspace, project, destination, delivery epoch, handoff, and current
unsealed allocation. The publisher serializes against acquisitions on the
existing project authority lock. The fence excludes only the requested
destination from fresh leases and final permits; it preserves both the
backlog and the ability to finish work whose permit already committed.
The same request and bound generation return the original receipt after a
lost acknowledgement; an expired new request cannot publish. An accepted
pause survives expiry and authority rotation. A resume can remove only the
specific fence under its current authority, never the destination's independent
disabled state or a broader hold. Separate immutable receipts prevent a
delayed pause or resume retry from changing the newer projected state.
A rotated authority cannot release an older hold without reconciliation.

The opt-in commissioned Go worker uses the read-only predicate before
selecting a candidate so an older paused event does not starve its siblings.
The trigger remains authoritative if a pause commits after selection. Verify
all fleet workers use this mode before rollout. Do not enable the Ops request
flag from this rehearsal. It proves database fencing, not
fleet-wide use of final permits or an absence of in-flight requests. The
HTTP response remains pending until a trusted publisher records a matching
database receipt. Run
`psql -X -v ON_ERROR_STOP=1 -f dataplane/ops_destination_hold_rehearsal.sql`
against an empty disposable database.

## Explicit publisher integration

A dedicated operator-controlled process can execute
`publish_ops_go_destination_hold` for one recorded workspace/request,
with the exact configured target UUID and attested worker delivery epoch.
It reads the dedicated publisher DSN from its environment and is disabled
unless `HOOKSTRIDE_OPS_GO_HOLD_PUBLISHER_ENABLED=1`. Do not configure the
publisher credential for the HTTP application or invoke the command
periodically as part of this foundation deployment. Grant only the
pause and, only if needed, resume functions to the already-pinned restricted
publisher. The internal change function and receipt tables remain inaccessible
to that login.

The command revalidates the Django scope before contacting Go and again
after the Go transaction commits. It persists the fence version, delivery
epoch and confirmed time together. An interrupted attempt is reconciled
using the identical request. It must never create a fresh request to force
a retry. Go refuses new writes after the fixed request deadline but can
return the original receipt if the authority and the exact binding still
match. A lost acknowledgement during an authority change still requires
reconciliation; an unconfirmed response is not proof that no hold exists.

An exact API retry returns the historical database receipt as
`fence_confirmed` (pause) or `fence_released` (resume), with `applied: false`
and `inFlightMayComplete: true`. An older receipt is not the current state.
These receipts do not infer fleet health, worker attestation or HTTP drain.
Keep both enable flags off outside disposable rehearsals until rollout and
recovery have been independently verified. There is no Go workspace hold yet.

## Disposable Go workspace admission and dispatch fence

`dataplane/ops_workspace_hold_draft.sql` extends the optional Go database
fence to a complete commissioned Production workspace. It checks the pinned
target, current grant and exact project set under the commissioning lock.
It refuses a partial, stale, or independently owned workspace. The database
preserves immutable request receipts; a stale restore cannot release a
newer hold and an exact retry cannot change the current state.

A hold prevents new event inserts, new delivery leases and final permits
for the workspace. Acceptance operations that insert a new event roll back
together with that event if blocked. Existing idempotent responses are not
revoked, and previously authorized work can still finish. Backlog and
destination flags are unchanged. Testing and unrelated workspaces are not
held. The existing opt-in worker candidate predicate skips held rows;
the transaction guards still resolve a concurrent change after selection.

Run `psql -X -v ON_ERROR_STOP=1 -f dataplane/ops_workspace_hold_rehearsal.sql`
in a disposable database. This does not wire an Ops route, grant any role
by default, suspend Django account access, or attest that every worker is
using the final-permit path. Do not install automatically. Before enabling,
define truthful cross-runtime reconciliation for split outcomes, expired or
rotated allocations, and restore; verify hosted rollout and rollback.

The current Ops workspace action can record a supervisor-scoped suspension
intent when `HOOKSTRIDE_OPS_GO_WORKSPACE_HOLD_REQUESTS_ENABLED` is
explicitly enabled. The active Production project set, handoff and
current allocation must match exactly; mixed or incomplete ownership is
refused. An identical request returns its pending, unconfirmed or historical
receipt. A second request cannot replace a pending operation. The API
never calls Go or mutates either runtime directly. Restore must name the
latest confirmed suspension version and match the exact Django hold,
activation revision, and commissioned scope. The request flag stays off
by default.

### Disposable cross-runtime suspend coordinator

`coordinate_ops_go_workspace_suspension` confirms the Go database fence,
then records the Django dispatch hold and account suspension in one Django
transaction. It checks the complete scope, enabled Django admission guards,
and a drained legacy backlog before and after the Go transaction. The Go
credential is private to the operator process. If Django cannot confirm
after Go commits, keep the Go fence and retry the exact request; never
issue a replacement request or assume that timing out removed the fence.
An exact retry reports historical confirmation of both database fences,
not an attestation that every Go worker stopped. Work whose permit had
already committed may still finish.

The coordinator requires `HOOKSTRIDE_OPS_GO_WORKSPACE_PUBLISHER_ENABLED=1`
and a separate `HOOKSTRIDE_OPS_GO_WORKSPACE_PUBLISHER_DSN`. Keep both the
command and the request flag off for all non-disposable runs. Expiry and changed authority
still require reconciliation; hosted worker attestation is not available.
This is not customer checkout or a credit adjustment.

### Disposable cross-runtime restore coordinator

Run the same dedicated command with `--restore` and the restore request
ID, not the original suspension ID. Both databases retain versioned
operation receipts. A repeated request does not reapply a historical
hold; a fresh restore cannot remove another hold, override an independent
inactive-account write (even an explicit False-to-False update), or alter
projects and destination flags. Django's PostgreSQL activation revision
trigger is mandatory. Older suspensions without an ownership revision and
holds whose current allocation or authority changed cannot be restored
automatically.

The coordinator acquires the Go authority and obtains the uncommitted
release receipt first, then revalidates its Django ownership under lock
before allowing the Go commit. If verification fails, Go rolls back and
both fences stay held. If Go commits and Django does not, Django remains
held; replay the same request and reconcile, rather than claiming success
or issuing a replacement. Once Go commits, dispatch can resume before
Django records its receipt: this is not a distributed atomic commit or
fleet attestation. Completed HTTP receipts remain historical and do not
report `applied: true`. Keep the request and publisher flags off outside
disposable rehearsals until operational activation and failure procedures
have been independently verified.

### Versioned existing-fleet expansion (default off)

`dataplane/install_ops_workspace_hold.py` is a separate Go schema expansion
for an existing Release 2 fleet, **not** `init-schema`, a Django migration,
or the empty-database rehearsal. Review the exact release and qualify the
already-commissioned restricted publisher and worker before considering
the expansion. Use a separately provisioned no-inherit Ops login; never
reuse the Celery refresh publisher or alter the configured project
publisher. The installer does not create accounts, set passwords or
publish holds. It grants the independent login only schema use and the
version-qualified hold entrypoint, and grants the worker the existing
candidate predicate. Do not give the schema owner credential to any
runtime process.

With the owner DSN passed privately through
`HOOKSTRIDE_OPS_GO_SCHEMA_OWNER_DSN` (named database and verify-full TLS),
the CLI forces GSS encryption off and verifies the connected libpq session
actually negotiated TLS before checking the database. The loopback non-TLS
rehearsal uses the internal SQL path only. Then
run the installer with `--database`, `--target` and
`--ops-publisher-role` for read-only planning, with independent approved pins
`--expected-system-identifier`, `--expected-server-address`, `--expected-server-port`
and `--expected-publisher-oid`. The schema owner must already be able to inspect
`pg_control_system()`; do not broaden public or runtime roles for the check.
The plan covers the connected TLS host/port, actual writable primary and
the installed Release 2 baseline. Independently verify the exact source
and plan SHA. The installer does not replace the authenticated
`verify_production_publisher(target)` check or the actual commissioned
worker's readiness and final-permit qualification. Treat both as hard
preflight gates. Apply only under the existing deployment
writer lock, with explicit approval, by supplying `--apply-plan SHA256`.
The additive changes and recorded catalog fingerprint commit together;
exact repeats verify without changing holds or receipts. A different
target, changed function or guard, unversioned Ops objects, or role-scope
mismatch requires reconciliation rather than a reset. Don't run the old
rehearsal script or drop/replace active fences on an existing fleet.

The corrected coordinator uses only the version-qualified entrypoint.
R2 image receipts do not prove that the schema expansion was installed:
verify the recorded source and installed catalog fingerprints separately.
Keep request and publisher flags off until the actual restricted roles,
all workers' final permits, and the authority/rollback proof have been
independently staged. Roll back first by keeping actions disabled and
retaining the additive guards and receipts, not by downgrading a database
with active holds.

`dataplane/ops_workspace_hold_upgrade_rehearsal.py` is limited to a fresh
loopback database named `hookstride_ops_upgrade_fixture`. It builds the
Release 2 bootstrap, then seeds an existing disposable commissioned
inventory before applying and verifying the Ops expansion. It is not an
installer or a deployment-time command.
Use its `--prepare-only` option on a separate fresh fixture database to
prepare the versioned publisher for the Django two-database integration
test. That test accepts only the expected loopback database and the
`ops_fixture_publisher` fixture login.

For the trusted versioned publisher, a new receipt is also checked during
PostgreSQL deferred commit validation. A fresh operation which waited past
its request deadline rolls back its receipt and projection together. An
exact retry of an already-committed receipt creates no new row, so it can
still reconcile after the deadline. This is a database precommit check,
not a claim about the wall-clock moment of WAL fsync. The publisher
connection is private to the coordinator and does not accept arbitrary SQL
or change constraint timing.
