# Configurable automatic replay — approved policy and rollout

## Approved plan contract (2026-12-18)

| Plan | Maximum additional automatic replays per original event | Available triggers |
| --- | --- | --- |
| Free | 0 | Manual replay only |
| Flex | 3 | Subsequent successful delivery (receiver recovery) |
| Team | 10 | Subsequent successful delivery or scheduled backoff sweeps |
| Unknown / unapproved custom contract | 0 | Manual only until a contract is defined |

Automatic replay resumes **the original event ID and frozen payload** and appends
to the original delivery-attempt history. Neither original delivery retries nor
automatic recovery consume additional event credits. A manual replay is a new
admission with its own event ID and normal quota charge. Do not add an auto-replay
quota deduction to the billing continuity workstream.

Use a 48-hour production recovery window measured from the first qualifying
terminal receiver HTTP 5xx failure. A repeat failure must not reset that window.
The caps count automatic replays, not ordinary delivery attempts. Authentication,
configuration and other non-qualifying failures must not enroll in recovery.
The separate managed Testing simulator uses 48-hour metadata retention; Go live recovery is production-only.

For every active commissioned Production workspace, the current canonical plan
controls inclusion. The global staging installer, restricted publisher and worker
health gate are runtime prerequisites, not a tenant rollout allowlist. The
legacy single-project pilot never publishes customer Auto-Replay policy. The
recurring fleet sync derives each exact scoped policy automatically; it does
not require an operator to enable individual workspaces or projects.

## Safe implementation order

1. **Foundation:** Define canonical plan ceilings and supported triggers, validate
   saved policy choices against the current plan, persist the destination policy
   shape with additive migration and bounded constraints. Existing rows retain
   the single-replay, successful-delivery behavior. No public mutation API or
   configurable cap or sweep expansion is enabled by this foundation. The approved
   48-hour production window and durable count reservation can ship before the
   expanded cap and sweep authority.
2. **Go execution:** Add a durable automatic replay count (one unit reserved
   atomically at each requeue, not at worker completion), preserve the existing
   replay marker and treat previously replayed events as having consumed at least
   one replay (including mixed-version writers) without rewriting retained payloads.
   Persist original failure time and latest qualifying failure time separately.
   Enforce the cap and non-renewable 48-hour deadline at selection and dispatch.
   Retain one automatic replay in flight per destination, original idempotency,
   scope and manual-replay exclusion. Fail closed on stale or downgraded policy.
3. **Scheduled sweeps:** Extend the existing Go scheduler, not the ordinary retry
   wakeup sweeper. Use bounded, fair due-work selection, receiver Retry-After and
   backoff, current commissioned authority, and the same atomic count reservation.
   Never manufacture a successful delivery or send synthetic traffic as proof.
4. **Projection and control API:** Authenticate the configured trigger and cap in
   the sealed destination policy, rotate the policy epoch when material settings
   change, and revalidate plan, workspace, project and destination after acquiring
   mutation locks. An unsupported saved policy after downgrade is not effective.
   The runtime must confirm compatible schema, worker and projection behavior before
   the API accepts configurable policy writes. No manual deployment switches.
5. **Dashboard:** Keep existing Testing controls and wire the live cap/trigger
   fields only after the execution contract is verified and deployed. Read effective
   policy from the server rather than inferring it from a plan name. Existing
   destinations remain at one until explicitly configured; no migration should
   create unrequested additional replay traffic.

## Required validation

- Free and unknown plans cannot enroll; Flex cannot schedule or exceed three;
  Team cannot exceed ten. Validate downgrade, paused and opted-out destinations.
- A failed automatic replay can be eligible again only within the original window
  and cap; a successful one does not duplicate delivery or double-charge the event.
- Concurrent success-triggered recovery, sweeps, manual replay, lease reclaim and
  policy replacement cannot exceed limits or create duplicate in-flight work.
- Test cross-project/environment and invalid/stale credential mutations, old and
  new writers/worker combinations, retention, bounded query indexes, PostgreSQL
  runtime role grants and workload fairness.
- Verify CI, CodeQL, review and dev delivery with real failure/recovery sequences
  before production promotion. Do not report configurable policies as available
  while only the Django foundation is in place.

## Commissioned worker authority gate

The deployed fleet bootstrap grants only `UPDATE(status)` on events,
no outbox INSERT, no destination configuration UPDATE and no attempt-history
SELECT. The current application-managed replay transaction uses all of these
restricted operations. Passing tests with the disposable database owner does
not prove compatibility with that worker login. Do not relax those grants
or the existing commissioning guard. Before enabling configurable caps or
sweeps (or promoting this change to the real fleet), implement a bounded
recovery reservation operation that independently derives the canonical
project and destination from a valid lease, verifies session login and pinned
authority epoch, verifies the persisted receiver result and current policy,
and atomically writes only recovery state and the original event's outbox.
Test it under the actual restricted login, including revoked authority,
foreign scopes, duplicate reservations and an expired lease.


### Reservation authority acceptance contract

Split recovery and scheduled trigger entry points, but share one internal atomic
reservation primitive. Recovery must consume persisted evidence of a qualifying
2xx after the failed event and derive its scope from the finishing lease.
Scheduled selection must instead derive scope from the current pinned scheduler
authority; it cannot use a fabricated lease, receiver outcome, or caller-supplied
effective plan. Neither entry point returns payload, configuration, or credentials.

Under the destination coordination lock, select at most one bounded, due candidate
for that scope (oldest due time then event ID). Re-check active project and
destination, Production environment, unexpired projected policy and epoch,
exact trigger and current plan cap, original-failure deadline, due time, and
absence of manual replay or pending automatic work. Lock the event in the same
order as manual replay and reserve `greatest(count, legacy-marker-as-one)+1`
with a conditional update, then insert the original-ID outbox row atomically.
Any insert failure rolls back the count and status. Do not touch admission,
monthly usage, billing, or payload retention. Preserve the original failure time
and advance due time only after a later qualifying failure; no interval resets.

First hosted test: provision the actual restricted worker login in disposable
PostgreSQL; assert existing direct-table mutations remain denied. Have two
independent worker connections contend for the same eligible event, ending with
one reservation, one original-ID row, and unchanged usage. Repeat with a stale
epoch, different project, and revoked authority; all must leave the original row,
outbox, and meter unchanged. Verify failed outbox insertion rolls back the
reservation. Keep scheduler invocation and any new EXECUTE grants absent until
this positive/negative restricted-login receipt exists. Owner-login integration
coverage is not a substitute.


## Staging runtime activation and acceptance

This is an isolated Development Production-mode capability. The two staging
Compose variants default to off; no production Compose or public ingress
activation is part of this change. A worker on the old contract never tries the
expanded recovery SQL; default-off fleet publication withdraws recovery policy.
The dashboard only exposes cap/trigger configuration after a short-lived
receipt from the actual restricted worker and the exact commissioned project,
handoff, generation and current workspace plan. A newly saved preference is not
shown effective until the next acknowledged projection.

For an already commissioned staging fleet:

1. Confirm the Development stack and exact expected database identity
   (hookstride_go_staging), current worker/publisher roles and reviewed image.
   Render (do not execute blind) bash deploy/go-staging/render-auto-replay-install.sh
   <expected-staging-target-id>. Apply that operator-reviewed transaction only
   with the pinned staging schema owner. It grants only named SECURITY DEFINER
   functions to the existing restricted worker and separate publisher, and rejects
   wrong targets and non-staging databases.
2. Config-sync uses the restricted replay publisher connection, falling back to
   the existing polling publisher after verifying its replay authority and target.
   The read-only preflight checks all three restricted publisher procedures before
   calling the target receipt. Missing/incomplete optional replay capability is
   explicitly unavailable; ordinary funded delivery continues without generating a
   PostgreSQL missing-function error. An explicitly configured replay publisher with
   incomplete authority fails preflight. A mismatched target is always refused.
   Do not grant a function or apply the installer merely to suppress that diagnostic.
   Workers detect replay database permissions on startup. No feature toggle is needed.
3. Verify worker preflight/receipt, sync readiness and the scoped project recovery-settings
   API response. Configurable is false until the live worker and source projection agree.
   Available modes and maximum cap derive from current paid plan. Configuration PATCH
   requires a specific HTTP destination and exact trigger plus integer cap; old clients
   can still save their enable/disable preference.
4. In a separate operator-approved Development paid workspace and disposable HTTPS
   receiver, cause one original event to exhaust normal retries on receiver HTTP 5xx.
   For recovery-triggered policies deliver a separate genuine event successfully;
   for Team scheduled policies allow the bounded sweep to become due. Verify original
   event ID/payload, attempt history, unchanged project/workspace charges and cap.
   Test a foreign project, invalid lease, expiry, opt-out, downgrade and sealed grant.
   Do not fabricate actual receiver success or mutate production.

The hosted disposable Go fixture validates the rendered bootstrap and installer,
restricted worker receipt and dispatch, wrong lease and sealed grant denial, concurrent
reservations and unchanged project/workspace accounting. Local tests prove behavior
without accessing the Development or production databases.

For rollback, set the staging setting off on both processes and redeploy; the new
worker cannot dispatch expanded replay jobs and the next sync withdraws saved authority.
Preferences remain, but stale readback is not shown effective after expiry. Any live
credential or grant changes remain operator-controlled.

