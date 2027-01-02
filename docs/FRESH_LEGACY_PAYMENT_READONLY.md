# Exact existing legacy payment status, read-only

The initial owner-provided inventory on the actual legacy 4552257 serving
database reported six historical charges, two successfully recorded,
two pending/unknown, two failed/abandoned, two non-Free active subscriptions,
zero locally outstanding refund rows, zero queued messages, and zero active
delivery claims. The owner confirms these are personal test accounts and
waives their test entitlements for a fresh distinct DB launch. This is not a
refund/cancellation or entitlement modification. Preserve the original
database and records; never use this inventory to delete them.

The immutable reviewed helper reads only the exact expected count of local
charge references, amount, currency, state, granted credits and aggregate
subscription values within TLS READ ONLY PostgreSQL snapshots, with exact
DB name/OID/server binding, row-security fail-closed and physical relation
checks. It rechecks the same snapshot after the provider reads to detect
concurrent local changes. It sends only genuine legacy direct checkout
references matching the old application's generated format to the already
authorized Paystack domain, using the existing configured key privately
inside the actual running legacy Python container. No key, reference,
transaction ID, customer, refund ID, authorization object, provider raw
reply or request log is exposed. No fallback key, arbitrary URL, proxy,
redirect, payment action, settlement helper, callback, cancel or retry.

Official [Verify Transaction](https://paystack.com/docs/payments/verify-payments/)
uses GET and distinguishes API success from transaction state. We bind
reference, amount, currency, provider domain and numeric transaction ID
before any classification. Repeated provider transaction IDs across distinct
local references refuse the whole report rather than double-counting money. The mode is test/live from the configured key
prefix and checked against each provider response. If a reference is absent
under the currently configured domain (HTTP 400/404), it remains unverified;
independently check the other domain via the already authorized owner
dashboard. Ongoing, pending, processing, and queued may settle later.
A verified success in live mode is real money even if the payer is the
owner; the explicit owner test-entitlement waiver does not refund or cancel
the transaction. Reversed is not automatically a fully reconciled refund.
For verified successful/reversed receipts, the documented transaction-ID-
scoped [List Refunds](https://paystack.com/docs/api/refund/) GET binds
each result back to the same transaction, domain and currency, caps pages
and checks processed amounts. Other domain, dispute and external callback
retry/settlement review remain independent. No account-wide provider list.

Do not reopen an old checkout or ask the user to share a key. The new
database must not carry old checkout references or API/session/source
tokens; current candidate tests must establish that a late verified/signed
callback for an absent old reference is ignored/inert rather than generating
a new charge, allocation or credit. Preserve the immutable legacy history
for separate reconciliation. No live v2 deployment is authorized by this
helper, the owner's test entitlement waiver or even zero outstanding
provider reads.

On the pinned actual legacy VPS use the same verified serving container
and actual root local Docker socket as the aggregate preflight. Stream
only the exact reviewed script via stdin into the old Python runtime with
`--expected-database`, `--expected-oid`, `--expected-server-pin`,
`--expected-charge-count`, and
`--confirm owner-approved-exact-paystack-read-only-status-only`
only after separately authorized provider reads. Actual read-only role and
Paystack key must already be present; if unavailable, stop and inspect the
authorized provider dashboard manually, never copy credentials here.

## Separate database and role capacity

The actual old application role cannot create databases or roles. Do not
elevate it. Use the already authorized provider administrator's read-only
SQL console or existing private administrator connection to inspect the
prospective database name, old OID, current role capabilities and global
Go role inventory. The accompanying
`scripts/ops/fresh_database_capacity_readonly.sql` is only SELECTs inside
a bounded read-only transaction. Its current pins are actual old
`hookstride` OID 16384 and proposed new `hookstride_release2_fresh`;
the owner can explicitly choose a different distinct prospective name
before approval. No credentials, role names beyond known fixed Go names,
or database URLs are returned. If new absent, only metadata/capability
is proven; the provider dashboard must separately establish available
capacity/cost and authorize creation. If already present, never overwrite;
connect separately to it using the intended restricted database-owner
identity and repeat the empty-relation/routine/type/schema proof.

The fixed four cluster-global Go role names must be absent before the
reviewed split bootstrap or independently proven pristine; any unexpected
existing role/access is a blocker, never a reason to elevate the current
application owner. A zero current role count does not prove future old
object denial: after approved role provisioning repeat from the old
database (no old object reads, only privilege checks) and verify zero old
table, column, sequence, executable routine and schema CREATE authority in
all old non-system namespaces. PostgreSQL
PUBLIC CONNECT may allow old-DB connection even if object grants deny
reads/writes; record and separately review any connectivity. No old
database privilege changes authorized here. If isolation cannot be proven
without adjusting old DB security or provider topology, stop for owner
review. SQL result alone doesn't prove provider quota, pricing, credential
provisioning, DB-server TLS pin, backup, writer drain or traffic authority.
