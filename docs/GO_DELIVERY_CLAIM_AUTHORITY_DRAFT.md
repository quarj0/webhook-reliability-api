# Named-project Go delivery claim authority contract

This draft is a **disposable PostgreSQL test**, not a staging or production
migration. Normal schema initialization does not read the draft SQL. The project worker can opt into startup validation with
HOOKSTRIDE_GO_REQUIRE_DELIVERY_AUTHORITY=1 and a positive decimal
HOOKSTRIDE_GO_DELIVERY_AUTHORITY_EPOCH. Select projects with the same
commissioned epoch in one pool. Each transfer increments that epoch, even
when returning to a previous compatible login. Start a fresh worker pinned
to the new epoch after draining. Never reuse an old environment during
rollback. A reconnect retains the process epoch. This is a freshness check
for stale processes, not a credential or a substitute for separate logins.
Require direct PostgreSQL connections that preserve startup parameters.
The worker verifies the authenticated
login, all selected active projects, unexpired configuration and ten
enabled triggers. A missing schema fails closed. Leave this disabled on
deployed workers. The startup check cannot replace database enforcement.

The existing claim query takes an outbox lease with an ordinary SQL UPDATE.
A Go version, preview response, or API schema check does not prove that an
older worker cannot run that same UPDATE. The proposed contract guards
new leases in PostgreSQL using the database connection's authenticated
`session_user`, not a caller-reported version or an application header.
A reviewed compatible login and the known old login must be distinct,
unprivileged, and unable to write the project authority. Table or schema
ownership must not be shared with worker logins. Reject table-level and
column-level project writes and outbox TRUNCATE grants for either login;
TRUNCATE bypasses row-level triggers. Do not commission while any
existing lease token remains, even if its expiration has passed. The
commissioning transaction must use READ COMMITTED so a committed lease from
another connection cannot be hidden by an older transaction snapshot.

The test uses separate fixture logins and the actual Go claim SQL. It first
proves the old login can take a lease, proves an undrained lease or unsafe
project privilege blocks commissioning, then installs a scoped v2
ciphertext after authorization. The trigger checks unleased and leased
outbox updates and deletes, event status changes, and attempt inserts. The
fixture grants both worker logins the permissions needed for the ordinary
retry and terminal completion path. The old login cannot finish even with
a current token. A superseded token fails for the compatible login too.
The compatible login recovers an expired lease and schedules a retry.
A previous compatible login completes the pending retry after transfer, with
two durable attempts and no remaining outbox entry. External delivery stays
at least once. An expired lease can correspond to an unrecorded HTTP success.

Workers have no intake insert grant or configuration publishing grant.
Commissioning checks worker membership and rejects unsafe privileges on
the tested tables. The outbox table owner retains maintenance authority.
A separate publisher installs scoped destination configuration. Even an
accidental configuration update grant cannot authorize the legacy worker.
Only operator-attested compatible logins can take over. Each transfer
checks the previous login and expected generation under a project lock
and advances the generation, preventing reuse of a stale transfer request.

Real grants and subsequent grant drift, Django configuration sync,
retention function ownership and grant review,
notification and replay rights, history access
and tenant-specific reads still require independent controls. Legacy workers
retain their behavior on an unrelated uncommissioned project.

To run it on the disposable loopback database
`hookstride_data_plane_test` with the existing disposable admin test DSN:

```sh
cd dataplane
go test -count=1 -run '^TestDeliveryClaimAuthorityFencesLegacyWorkerBeforeV2$' -v
```

The fixture uses the existing `HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL`
test mechanism. Never point the test at a deployment database.

Before integrating any schema change: verify all real worker logins and
privilege/role membership, benchmark shared per-project lock overhead and
configuration-sync interactions, rehearse old dispatch drain plus safe
rollback, and prove the scoped API/worker/config publisher ownership and
metering contract independently. Passing the fixture is not evidence a
hosted runtime is commissioned. It provides no authority removal, rollout trigger or provider claim.

The restricted dispatch test enables adaptive destination limits and circuit
breaking for a signed v2 request. The database checks the commissioned login
on writes to circuit, permit and dispatch limit rows. Startup requires all
three triggers. Commissioned fixed concurrency uses the same coordination
row with a constant limit of two. This avoids granting configuration writes
to the worker. Uncommissioned fixed workers retain the original lock path.
Drain workers before changing modes.

The restricted worker increments the project sequence and inserts notices
in the completion transaction. It cannot read notice history. The test
drives five signed dispatches returning HTTP 503, verifies the circuit
blocks the next claim, then completes a half-open retry with HTTP 204.
The operator checks the ordered opening and recovery notices and the
retained attempt records. A stale login cannot publish either change.

Commissioned workers run retention through the bounded function in
`delivery_retention_authority.sql`. The disposable fixture installs the
function and revokes public execution in the same transaction. Its owner
performs cleanup. Worker logins receive EXECUTE without direct history
deletion grants. The function checks the active project and authenticated
login under a shared project lock on each sweep. Noncommissioned workers
retain their existing cleanup path. Test both paths whenever changing
retention policy. The routine is excluded from normal schema initialization.
