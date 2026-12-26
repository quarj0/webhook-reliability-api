# Initial Free production authority for first signup

The existing production refresh was deliberately restricted to already-owned
workspaces. On an empty clean launch it can report healthy while the first
signup's source project has no Go binding. The stale DEV auto-commission
candidate uses an owner/sync connection and is not a production solution.

This narrow production candidate adds one publisher entrypoint, no direct
application table grants and no new paid or Testing authorization. The existing
shared TLS publisher and periodic refresh require the same exact worker
compatibility attestation, restricted roles, schema guards and target UUID.
A pristine new workspace with exactly one active Production Free direct
project and active owner can use the existing committed Django Free reservation.
Any historical metering/event/receipt/inbound history, live local forwarding,
billing record, non-Free subscription, sibling/archived project, other
handoff or target/grant is refused. There is no operator-defined API-key or
quota override: the source reservation must be first epoch, matching exact
same workspace/project, target and unused current calendar allowance.

The restricted publisher independently locks the exact source workspace
and immutable project with existing source admission guards, derives the
target scope from persisted source, creates an inert target and finite grant,
calls the existing strict compatible-worker authority helper, then sets the
source epoch and target active atomically in the same PostgreSQL database.
No target key/destination/inbound configuration is published in this step.
Config lease is deliberately expired until the existing source snapshot
fingerprint and restricted publisher installs the verified current config.
A failed or stale source-only reservation can be released only by the existing
source owner in the same DB after advisory/workspace/project locks prove the
exact first Free allocation is unobserved, every source fence is null and no
matching target project/binding/grant/membership exists. Ambiguous successful
commits are never released. A rejected/expired source-only reservation therefore
cannot indefinitely park Free credits or inflate a later month/epoch. Initial
activation verifies idle publisher target pin and exact same database/OID/server
metadata before reservation; current source and Go schema owner must be the exact
same existing owner, and owner membership and active user rows are locked.
An interrupted activation either rolls back all authority writes or retries
the exact existing binding without changing its grant/counters. Existing
paid/current refresh paths are unchanged; the ordinary app/scheduler never
uses a recurring administrator or schema-owner Go connection.

The configured production worker role also fails closed for pending legacy
Django admission; it cannot create history before first Go authority. The
fresh production runbook retires public v1 event/ingest URLs and keeps existing
billing reservations paused until reviewed paid activation. Existing ordinary
legacy configuration is unchanged. The same production refresh command recognizes only eligible pristine Free
uncommissioned workspaces. Existing readiness metrics must not substitute
for actual customer event acceptance. New clean signup activates on the
production periodic refresh; a configuration failure remains unavailable
and is retried, not silently opened. Actual worker compatibility, exact
release/host and source schema remain prerequisites for real cutover.

Hosted disposable test performs real verified email account signup (mail
transport mocked, no external messages), creates actual project/key and
destination, uses restricted publisher and API logins, checks pre-activation
and interim HTTP v2 denial, then calls actual Go v2 POST over loopback and
duplicate stable identity, cross-project denial, exact one charge/outbox,
and idempotent initial authority retry, ambiguous-commit release refusal,
actual revoked-owner-after-reservation compensation, changed-quota source-only release,
stale UTC-month recovery
and wrong-target no reservation. Separate existing private production
image rehearsal still verifies production TLS/egress/network/role boundary.
No production role, database, user, event, payment or traffic is modified in
this review candidate.
