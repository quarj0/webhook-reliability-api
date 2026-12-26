# First fresh production launch — review-only one-shot path

Normal rolling Release 2 admission, private verifier, controller, role guards,
and existing historical data are unchanged. Owner's statement that all current
accounts are internal test accounts permits considering a fresh launch, not
deleting existing data or assuming zero outstanding work.

Use a distinct logical PostgreSQL database on the existing authorized DB
infrastructure **only** if read-only capacity and separated administrator
authority are verified. Do not substitute a second schema in the old database;
the runtime requires explicit database identity and public/hookstride_data
schemas. Do not create a new provider resource or change old permissions. The
four role names are cluster-global: if already existing non-pristine or
privileged roles cannot be safely used under the exact existing split bootstrap,
stop for a reviewed role plan. Never elevate the application/schema owner.
Default cluster CONNECT may exist; verify no old database object access for
new logins, actual target pin and separately scoped DSNs on real infrastructure.

No existing controller flag implements this path: legacy applies require old
binary/migrations ready after expansion; runtime v2 applies already require
commissioned dual route and old Go processes. Preserve those regular guards
and never use them to bypass first activation. This standalone coordinator is
not installed or connected to a real adapter. Before actual use a concrete,
independently reviewed host adapter must prove the existing route writer lock,
automatic controller/recovery fence, exact immutable current-main receipt, old
route and DB/backup identity, distinct new DB OID and target UUID, real
read-only user/paid/refund/pending/lease/callback/broker counts and owner
classification of any internal test accounts, private released-candidate
schema and restricted role/TLS/egress/signed delivery readiness. The
contemporaneous old encrypted backup must have isolated restore proof; never
delete or migrate the old database, revoke its working credentials, or restore
a stale archive over any writes.

1. Prepare reviewed new runtime privately against new DB, no customer data,
   no public writes, no credentials printed. Confirm actual isolated new
   candidate migration graph and immutable Django/Go/egress image receipt.
   Do not assume existing source main runtime equals fully staged v2.
2. Explicit owner approval of the exact immutable plan hash, including both
   database OIDs, same server pin, separate new target UUID, exact source
   backup/restore/initial quiescence and candidate scope/role receipts and route.
3. Under existing writer lock, journal a retryable maintenance fence before
   accepting any new writes. Return 503 + Retry-After for all mutation routes,
   provider callbacks and webhook intake while fenced; never silently accept
   and drop. Drain/stop legacy API writers, worker/beat/recovery while preserving
   queues and verify actual DB/broker/provider obligations, old backup state,
   and exact private candidate health. Stop if work remains.
4. Verify candidate receipt again, switch to the new route while still write-
   fenced, prove route, distinct DB and actual old writer shutdown. Persist the
   commit before any public writes on the new database. Open only new writers.
5. Precommit failure restores old route/writers only if new never writable and
   old database intact. Persist rollback authority before opening old writers;
   recovery resumes the exact old route without requiring an unchanged backup
   after legitimate restored old writes. Every recovery must fsync the exact
   authority record and its directory before opening writers. Postcommit failure
   fences new writes and recovers forward with exact new route/DB. Never restore old automatically after
   any possible new writes or authority; no old data is erased.

The hosted fixture creates **two disposable logical databases on one PG18.7
service** and an old sentinel. Existing exact main fresh Django migration,
Go schema bootstrap, restricted role tests, actual image rehearsal run on the
new synthetic database. Then actual session roles cannot read/mutate the old
sentinel; old marker and absence of Go schema are unchanged and OIDs differ.
It does not prove production provider capacity, full v2 source composition,
live route/maintenance middleware, or real secrets. The concrete adapter must
also prove actual separated new Django login/schema-owner authority over TLS,
with no old object read or mutation, no elevated runtime role, and no implicit
administrator fallback; the CI bootstrap owner is synthetic and does not prove that. Unit simulator proves
journal crash/rollback phases and no ordinary controller changes. All CI data
is synthetic; no remote DB creation or actual launch is authorized by this PR.

Release readiness still requires current staged v2 runtime and main authority
contracts to be safely composed (including #1268 mixed source and #1270
restricted read draft, versioned write/inbound/scope publisher and exact
readiness), full native tests, immutable new main image receipt and concrete
host/route adapter. No rolling-overlap bridge is required only after the
separate DB and old-write quarantine are proven, not merely by asserting
zero users.
