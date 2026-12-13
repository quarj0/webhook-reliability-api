# Named-project Go delivery claim authority contract

This draft is a **disposable PostgreSQL test**, not a staging or production
migration. Normal schema initialization does not read the draft SQL. It does
not change the active worker, configuration sync, API capabilities, publisher,
settings or deployment.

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
The compatible login recovers an expired lease, retries and completes, with
two durable attempts and no remaining outbox entry. External delivery stays
at least once. An expired lease can correspond to an unrecorded HTTP success.

Workers have no intake insert grant or configuration publishing grant.
Commissioning checks worker membership and rejects unsafe privileges on
the tested tables. The outbox table owner retains maintenance authority.
Real grants and subsequent grant drift, a scoped configuration publisher,
circuit/permit mutations, notification and replay rights, history access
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
hosted runtime is commissioned. It deliberately provides no re-enrollment,
authority removal, rollout trigger, or provider claim.
