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
