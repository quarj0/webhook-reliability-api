# Release 2 private production Go infrastructure

This is a separate private candidate, not a replacement for the live Django Compose
application or managed rollout controller. Do not deploy it from a branch push.
The production API and all Django workers remain unchanged during preparation.

## Prerequisites

- Verify exact candidate CI and immutable Go, Go egress proxy and Django image
  digests. The separate Go receipt is published only by a successful exact main
  push using the existing private R2 release transport. The trusted read-only
  verifier accepts it only with matching successful job evidence and checksum:
  `python scripts/ops/verify_production_candidate.py RUN_ID --kind runtime`.
  The unified verifier requires Django, Go and Go egress receipts from the same
  successful CI attempt and rechecks main after reading both receipts. Use
  `images.django`, `images.go` and `images.go_egress` as the image references. Never build a runtime image on the deployment host.
  The image rehearsal proves schema initialization on disposable PostgreSQL,
  required database configuration and Squid configuration parsing, not full
  production topology or commissioning. Verify the actual deployed restricted
  roles, network isolation and delivery authority separately.
- Run the read-only `audit_go_production --expected-database DATABASE` command
  against the actual production control database with the candidate code.
- Use the existing production PostgreSQL database, with separate schemas,
  distinct restricted worker credentials, and full certificate verification.
  Do not create a second database or reuse the staging authority identity.
- Provision the Go schema separately. The production-only renderer
  `sh deploy/go-production/render-fleet-bootstrap.sh EXPECTED_DATABASE EXPECTED_TARGET_UUID`
  emits SQL for private operator review, not execution. It refuses an existing
  Go inventory, wrong pin, wrong schema owner and partial authority setup.
  When the authenticated application/schema owner has no `CREATEROLE` (as
  intended for production), do **not** grant it role-administration privileges.
  After the approved backup, Django forward migrations and empty Go schema
  initialization, render `--create-roles` and `--precreated-roles` as separate
  transactions with the same expected database and pinned Go target UUID.
  The split path requires PostgreSQL 16 or newer. Review both before execution.
  The first must run as the separate authenticated
  database administrator and creates only the four restricted logins with null
  passwords. It grants CONNECT on the exact shared database to API, worker and
  publisher only, so the runtime works when PUBLIC CONNECT has been revoked.
  The legacy login remains inert and receives no CONNECT grant, and the first
  transaction grants no schema or table privileges. The second must run as the authenticated
  schema owner, rejects partial, privileged or non-pristine login inventories,
  and installs the existing scoped grants and authority contract. The combined
  invocation remains available for the disposable rehearsal; production uses
  the split mode when role administration is separated. Do not install runtime
  passwords or start workers until both transactions and actual privilege/TLS
  verification succeed. If the second transaction fails, retain the inert
  logins for explicit operator inspection; do not elevate the application
  role or rerun the role-creation transaction.
  Its worker grants are explicit. The API login receives only bounded,
  credential-scoped read, event intake, replay, fan-out, admission and
  source-capability-scoped inbound entrypoints. It cannot read or modify
  event, credential or quota tables directly. The bootstrap installs no
  passwords and does not attest the worker. Startup and ongoing readiness
  require the live TLS identity pin and the complete function/privilege
  proof; a database ping alone does not establish application readiness.
  Production uses the scoped transactional acceptance path, not the
  owner-only batched SQL fast path. Measure throughput and latency on the
  private stack before switching traffic.
  Do not apply the rendered SQL to a live database merely because rendering succeeds.
- Inspect existing Docker subnets and reserve the two private bridges; create
  the external Go private bridge as an internal network. Verify its actual
  isolation on the host. Supply the verified database hostname, CA and network.
  The existing production Traefik proxy must also join only that private
  ingress bridge; it resolves generation-specific Go API names there.
  Persist this external network attachment in the actual managed proxy
  configuration so container replacement cannot disconnect v2 ingress.
  Do not attach the proxy to the Go database, delivery, or upstream DB bridges.
  Inspect the actual proxy Compose configuration before changing it; do not
  edit generated deployment files or replace a healthy proxy blindly.
- Render the private Compose configuration locally and pipe JSON directly to
  `python scripts/ci/check-go-production-compose.py`. Never log rendered secrets.
  Go API/worker DSNs must target the same database on port 5432, use
  `sslmode=verify-full` and `sslrootcert=/run/hookstride-db/ca.crt`.
  The original hostname maps to the TCP gateway so TLS identity is retained.

## Remaining commissioning gates

The private candidate has no public routes, no automatic schema installer,
and no configuration publisher. The next steps are a production-reviewed
bootstrap, scoped API privileges, a config-sync service that cannot freeze
workspaces before admission/routing readiness, and journaled integration
with the existing production route controller. Existing Django-managed
sources, historic inbound receipts, legacy HTTP receivers, and workspaces
with unsettled grants must remain on their proven path until supported
handoff is verified. Do not retire Django delivery consumers while they own
pending deliveries. Do not roll back an irreversible admission epoch by
reverting code or restoring a stale production database.

The Compose template and static validation are preparation only; neither
proves live DNS/TLS, actual network isolation, credentials, throughput, or
commissioning. No live changes are authorized by this document.


## Permanent deployment contract and completion gate

Keep the existing `hookstride-api-rollout.service`, timer, trusted host
installation, production receipt bucket, shared writer lock and recovery
entrypoint. Do not introduce another release-numbered controller, timer, database,
or set of permanent credentials for ordinary feature releases. Release 2 is
the one-time transition from Django-only deployment to a Go and Django stack.

The existing controller is schema-neutral and its full-stack transaction manages
Django workers only. Receipt generation and private Go startup are not evidence
that these limitations have been removed. The permanent controller must:

- Discover successful exact main CI, authenticate the complete runtime image
  set, and compare complete commit trees when the compare API caps its output.
- Reuse persistent, root-owned configuration, network identities, database
  roles and secrets; stage immutable candidates without changing live routing.
- Handle ordinary Go and Django changes without release-specific path approvals.
  Rehearse compatible schema expansions from the serving schema, run approved
  forward migrations once under the existing deployment lock, and hold unsafe
  or irreversible schema changes rather than automatically downgrading data.
- Reconcile configuration and delivery ownership across revisions, drain workers
  safely, verify readiness, and journal routing changes under the same writer
  lock. Preserve durable admission and billing authority during recovery.
- Retain only the active and necessary rollback runtime generations after
  verified success; never delete persistent volumes or outstanding delivery work.

Completion is an operational result, not a green unit-test suite. Record the
initial commissioning receipt, then **two successive ordinary main merges**
(one Go runtime change, one Django change with a backward-compatible migration)
using the same installed controller, timer, configuration and database roles.
Require exact-revision live readiness, synthetic intake and delivery, no lost
or duplicated claims, correct quota accounting, and an interrupted-candidate
recovery exercise in a disposable environment. No manual configuration or
new release-specific scripts between the two merges. Until those checks have
passed, report the architecture as incomplete. A test with simulated services
does not replace the live repeat-deployment evidence.


### Forward migration implementation

The reusable `production_expand_schema` management command accepts only atomic
forward additions of nullable, unconstrained scalar columns without defaults.
The read-only invocation reports an exact pending migration plan. Application
requires its fingerprint, the expected database, the same plan under a
PostgreSQL transaction advisory lock, and bounded DDL timeouts. It refuses
arbitrary Python/SQL, destructive operations, data rewrites and other changes.
The hosted PostgreSQL rehearsal applies a generated nullable-column fixture,
checks that the column is present and rejects stale plans and wrong databases.

The candidate controller now calls the expansion command through its existing
full-stack preparation path, under the shared writer lock and before candidate
readiness. It rejects edits/deletions of historical migrations, binds pending
migration names to newly added regular files, verifies the serving database
uses PostgreSQL TLS, revalidates exact candidate evidence before writing, and
checks the old runtime again after expansion. Additive schema changes remain
applied during application rollback; never automatically downgrade data.
The updated controller has not been installed or commissioned on production.
Full-runtime migration and Go rollout integration remain separate open gates.


### Graceful runtime replacement

The existing Docker lifecycle adapter can now target Go API, worker,
destination-probe and private database-gateway roles by exact Compose project
and container identity. The scratch Go image exposes a native PID 1 signal
check; the Python gateway uses the existing Python check. Gateway shutdown
closes its listener, drains existing connections and fails on a bounded
timeout rather than claiming a successful shutdown after interrupting a session.
The hosted image rehearsal now sends TERM to the actual probe container
after its handler is installed and requires exit status zero.

Do not activate the unified transaction merely because these primitives pass.
The Go egress proxy lifecycle, full host adapter, authority/config-sync
verification and public routing still require integration. In particular,
stopping the entire fleet in dependency order is not a zero-downtime ingress
rollout: normal releases need private staging and healthy ingress replacement
before retiring the old serving generation. Fixed-address dependencies must
remain stable unless a separately verified replacement strategy is available.



### Ingress generation retirement and readiness

The version-2 journal now commits the new generation before any prior Go
ingress is retired. If a stop fails or the process is interrupted after that
commit, recovery retries retirement of the exact former container IDs. It
must not restore a route to an ingress replica that may already be stopped.
The previous containers remain available as forensic evidence; no persistent
volumes are deleted. An unexpected third running generation blocks another
rollout.

The Go ingress lifecycle component inspects exact managed names, immutable
image receipts, generation-specific aliases, private bridge isolation and
container security profiles. It requires the Go API's private database
readiness, not merely public liveness, and the destination-probe server's
delegated authorization route to return 401 without contacting a customer.
The live observer additionally checks that neither ingress process can
bypass its private network. Failed HTTP shutdown no longer reports a
successful drain.

These are building blocks for the existing permanent controller, not a
commissioning command. Do not install the shadow changes without the
corresponding reviewed Go lifecycle module. The remaining host integration
must prove stable gateway and filtering proxy identities, worker database
authority, configuration publication, generation-specific Django upstream
configuration and real origin/edge traffic before ordinary automatic releases.

### Guarded configuration refresh

The existing fleet reconciler now offers
`python manage.py commission_go_fleet --refresh-only --expected-target-id UUID`.
It runs the same pinned-target and role/trigger checks as full commissioning,
then renews or refreshes only already Go-owned workspaces. Uncommissioned
workspaces are counted and left untouched; partially owned workspaces are
reported as blocked. The new mode cannot enter initial allowance reservation,
Django admission freezing or authority publication. It is suitable for the
recurring configuration publisher once its credentials and same-database TLS
connection have been verified. Initial ownership transfer still needs the
separate verified ingress and delivery handoff gate, not a recurring blind
`--apply` during private staging.

### Production database identity and worker readiness

The private production topology uses the dedicated `serve-production-ingress`
and `deliver-production-fleet` commands. They reject the wrong database
identity, wrong SQL login, privileged or inheriting SQL roles, and a
non-TLS database session. The worker also pins delivery authority epoch 1
and verifies the existing database-side delivery guards. The bootstrap
grants both roles only the narrow target-identity read needed for this
binding; it does not install API application privileges or attest worker
compatibility.

The worker's readiness listener binds only to loopback, and the container
health check executes `check-fleet-worker`. Readiness rechecks database
identity and authority, and is not a demonstration of successful delivery
for every workspace. Hosted image rehearsal uses an empty disposable TLS
database to test rejected target/plaintext connections and normal worker
startup and drain. This is not a production traffic or tenant isolation
acceptance test.


### Journal-compatible worker replacement

The Go worker lifecycle adapter validates the exact old and candidate IDs,
the verified Go image digest, the restricted container profile, unchanged
credentials and authority settings, and both isolated networks before any
mutation. It refuses concurrent consumers, requires a clean restart-fenced
peer before starting its replacement, and invokes both the native network
check and the live worker readiness command before enabling restart. The
same lifecycle supports rollback to the exact previous worker. This is an
adapter component; it is not yet wired to the live runtime-v2 host entrypoint.


### Retained dependencies and production-only refresh

The rollout's retained-dependency verifier checks the exact healthy gateway
and filtering proxy IDs, fixed gateway address, expected isolated bridges,
matching database configuration and CA, and gateway code/client signature.
It verifies the proxy image filesystem and runtime configuration against
the candidate receipt, refusing changed layers or unexpected executable
and configuration modifications instead of replacing live infrastructure.
A genuinely changed dependency needs its own reviewed replacement strategy.

The existing fleet reconciler also accepts `--production-refresh`, a
refresh-only operation that requires the named production roles, verified
TLS sessions, the same PostgreSQL database name and the pinned Go authority
UUID on both the Django and publisher connections. It cannot commission
new workspaces or freeze Django intake. The recurring task now uses the
restricted publisher rather than the initial commissioning connection;
runtime host integration and live validation remain required.


The existing Celery beat scheduler now queues the guarded production refresh
every minute when the commissioned production worker role is configured.
Expired queued tasks are discarded and a database session advisory lock
prevents overlapping refresh sweeps, including across rollout generations.
The task never runs the initial commissioning path. No new host timer or
feature-enable flag is introduced. The worker must have the dedicated restricted publisher database
connection and target pin; live refresh cadence and credential binding
remain commissioning acceptance gates.

### Generation-specific Django connectivity and retirement

Ordinary dual-runtime releases rebind only the reviewed private dashboard and
destination-probe Go origins. Public event and inbound origins remain on the
stable production HTTPS edge. Background processes with private Go origins
must already be attached to the commissioned isolated bridge; the rollout
does not attach a new network to a running service or relax worker egress.

New version-2 journals bind both Django API slots by exact Docker IDs in
addition to the Go and singleton service IDs. After the durable commit and
verified public route, the previous Django API drains gracefully before
previous Go ingress retirement. Rollback drains only the candidate API after
the previous route is restored. TERM intent and restart fencing are durable;
there is no forced termination. An older journal without API IDs cannot
authorize Django API retirement.

The same controller retains the current and immediately preceding full
runtime generations. On subsequent apply invocations it may remove only the
older, restart-fenced, cleanly stopped, managed containers from an exact
chain of two committed receipts. It verifies the live route and retained
runtime, rejects overlapping IDs and malformed receipts, and never prunes
images, networks, volumes or unmarked commissioning containers. Missing
historical receipts or already-removed peers do not authorize broader cleanup.

The production publisher's database-role separation remains a commissioning
gate. The existing fleet guard requires schema-owner authority, so recurring
refresh cannot yet be treated as a verified least-privilege publisher. A
restricted refresh contract must preserve workspace/project and allocation
scope, trigger checks and ownership fences without granting blanket schema
writes or bypassing row-level protections. Live production validation and
consecutive normal-release rehearsals remain required.


### Scope-aware recurring publication

Before a refresh can renew a workspace grant, extend Flex credits or publish
configuration, the target transaction verifies the complete active Go
workspace binding, exact worker and publisher login OIDs, handoff epoch and
existing grant allocation/epoch/project membership. It checks for extra
active target projects as well as missing or foreign project bindings. The
Django workspace and project admission fences are then rechecked under
the source-side lock. Publication repeats those checks under the target
workspace lock before touching a grant or writing any project configuration.
Expired or sealed prior grants remain valid ownership evidence for renewal,
but cannot themselves authorize new intake.

This adds a workspace/project index and negative tests for foreign bindings,
extra active projects, wrong publisher and wrong grant allocation. It does
not grant a restricted publisher login the schema owner's current powers.
That database execution boundary still needs a separately verified contract.


### Restricted grant publisher primitive

The private production bootstrap installs the narrowly granted
`hookstride_data.publish_commissioned_workspace_grant` operation. The
authenticated publisher session can provision a grant from a durable,
current Django reservation and publish a monotone held Flex extension.
It cannot supply arbitrary capacity, change tenant bindings, alter project
authority, open a grant after an unsettled prior allocation, modify
consumption, or perform direct table writes. The database verifies actual
session identity, the pinned target, the complete canonical source scope,
handoff and worker/publisher roles, allocation identity and grant
membership under locks. The function uses a fixed search path and no
public execute privilege.

The hosted shared-PostgreSQL rehearsal creates synthetic source and target
rows, rejects impersonation, wrong pins, foreign scope and unsettled
allocations, tests direct permission denials, and verifies idempotent
publication before rolling back. This is one restricted execution
primitive: the recurring Django orchestration still needs the scoped
configuration and settlement integration before the production publisher
can replace its existing owner connection. No production rollout or live
role verification is implied by installation of this contract.

### Restricted usage and expiry-seal snapshot

The bootstrap also installs `snapshot_commissioned_workspace_grant`. The
authenticated publisher can observe the consumed counter and exact project
usage for a pinned, currently commissioned workspace allocation without
direct metering-table access. A source reservation, complete fenced source
scope, matching Go binding, worker and publisher OIDs, grant identity and
membership must all agree. Under the workspace and grant locks, a fresh
READ COMMITTED usage query verifies the sum of the project counters. The
operation can seal an expired grant only, returning an idempotent final
snapshot; it cannot seal live capacity, invent usage, modify the source
reservation or charge credits. Usage inconsistencies fail closed.

The hosted shared-database fixture exercises actual usage metering, rejects
cross-workspace and stale authority, counter mismatches, direct reads and
early sealing, verifies repeated final snapshots, and checks that sealed
grants reject further consumption. The initial restricted operation requires
an exact source/target held balance; a committed but unpublished Flex top-up
needs separate reconciliation before this operation can return a final
snapshot. Refund-initiated early sealing remains outside this primitive.

The Django `reconcile_commissioned_usage` adapter calls only the restricted
snapshot operation on the target connection. It validates the returned
counter, project IDs and seal timestamps, commits the target transaction,
then uses the existing durable Django usage/settlement writer. Before a
source write it rechecks the immutable reservation identity and complete
frozen workspace scope under the normal Django workspace lock. This avoids
holding source row locks while a separate connection needs those same rows.
An observation does not deduct reserved Flex credits; a final settlement
deducts once and retries are idempotent. The dedicated hosted PostgreSQL
job tests the source writer and reservation/scope races with controlled
target snapshots, in addition to the real restricted SQL rehearsal. The
recurring scheduler is not switched to this adapter until restricted
configuration publication and remaining renewal/refund paths are complete.

### Exact-image egress denial rehearsal

The hosted image workflow starts the actual candidate proxy and probe on a
disposable internal bridge matching the production egress source ACL. A
synthetic dotted DNS name resolves to a private bridge address. From the
probe network namespace, a CONNECT request must receive an explicit Squid
access-denied response, not a TCP failure, timeout or unavailable proxy.
The authorized Go probe then checks the same hostname and must report it
unreachable. No public uplink is attached, no production credential is
used, and no customer-selected target is contacted. This tests the actual
image's private-destination filtering; it does not replace production-host
network isolation, real DNS/TLS and public-receiver validation or close the
outstanding parent security review on its own.

### Source-attested configuration mailbox

The bootstrap installs a single bounded configuration staging row per
commissioned workspace. The trusted Django source-table owner must create
the encrypted configuration and stage it in the same REPEATABLE READ
transaction. The mailbox accepts only a complete, exact fenced source and
target project scope, current durable allocation, existing Go worker and
publisher authority, and exact active API key, destination and inbound
source identities. It stores ciphertext-shaped configuration fields and
digests, not plaintext signing material, and a source-row fingerprint that
includes the reservation, configuration, route, delivery-contract and subscription changes.
Every successful stage replaces the previous stage and expires within 60
seconds or the current grant expiry, whichever is earlier. Explicit scoped
API keys or a nonproduction execution environment are refused by this v1
contract rather than silently projecting broader privileges. Additive
backend-dev environment and scope schema changes require coordinated
contract verification before a production promotion.

The Go publisher, worker and API logins cannot stage, read or modify the
mailbox directly. A hosted shared PostgreSQL rehearsal checks the complete
source scope, foreign keys, missing configuration, source fingerprint
changes, replacement and permission denials. The stage does not write any
runtime configuration, renew its lease, or transfer authority. The restricted publisher operation consumes the exact current stage under
Go workspace and source locks, rechecks the live canonical source fingerprint,
atomically applies the grant and entire workspace configuration, and removes
the used stage. A stage cannot be replayed: after an ambiguous commit result,
the caller must obtain a fresh source stage. The refresh cannot create project
ownership, change its login or handoff, revive expired inbound activation IDs,
or overwrite credentials belonging to a different project. Configuration
leases are capped by the grant expiry. The disposable hosted rehearsal checks
stale source state, incorrect stage/workspace, foreign key conflict rollback,
successful publication, omission revocation and stage reuse. The Django `stage_commissioned_configuration` adapter now uses the
existing configuration builder, checks the exact fenced roster and current
reservation, and constructs only digests and encrypted blobs within the same
durable REPEATABLE READ source transaction as the SQL stage. It has no target
connection or Go lease writes. Its live connection must be verified against
the source-table owner. Expired mailbox rows must be cleaned by the reviewed
source/publisher orchestration. The restricted Python publication adapter
requires committed source staging and the matching database pin, then calls
only the bounded SQL operation in its own READ COMMITTED transaction. No
recurring task is enabled by staging alone.

### Restricted recurring publisher preflight

The production bootstrap installs a read-only proof for the actual
authenticated publisher session. It verifies the database pin, four
unprivileged fleet logins, absence of table/sequence/CREATE privileges,
worker compatibility attestation, and the required ownership, intake,
delivery and retention guards. The binding lookup returns only the exact
commissioned workspace's current handoff and allocation IDs, with complete
source/target/member scope and matching reserved grant. It distinguishes an
uncommissioned workspace (no active Go scope and no source fence) from a
partial or conflicting handoff, which must remain blocked. Source owners
receive only the additional database pin read required by the staging
preflight. No direct publisher project-table grants are added.

Expired Flex snapshots can settle the actual smaller published grant
after a source-side capacity extension was committed but not published.
Open observations still require exact capacity; expiry, membership, usage
totals and source reservation identity remain mandatory.


The existing Celery refresh command now takes
`HOOKSTRIDE_GO_PUBLISHER_DATABASE_URL` (optionally
`HOOKSTRIDE_GO_PUBLISHER_DATABASE_PASSWORD`) for the actual
`hookstride_prod_go_publisher` login. This is a credential, not a feature
flag. It never falls back to the schema-owner/pilot
`HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL`. The source transaction uses
the authenticated Django source-table owner; both connections must use
verified TLS, the same database name and hostname/port, and the exact
same pinned Go database identity. On the isolated production Celery worker,
the publisher uses the existing private PostgreSQL TCP gateway
(`10.240.242.4:5432`), preserving the TLS hostname. No public uplink or
second scheduler is introduced.

Each sweep obtains the verified workspace binding, skips only fully
uncommissioned workspaces, reserves monotone Flex extensions in Django,
then stages/publishes the encrypted snapshot before observing Go usage.
At month rollover it settles the expired grant before creating a fresh
source reservation, revalidating the prior frozen project scope inside
the source transaction. Repeated attempts can reuse the durable current
reservation after a failed publication. An expired grant in the same
metering month remains blocked for explicit reconciliation under the
existing single-grant-per-month ledger; this work does not reset usage
or silently introduce a new billing policy. Live refund fencing and
plan-period transitions require separate verification.


The host controller's read-only full-stack preflight now rejects a
dual-runtime rollout without the existing production fleet marker on
both Celery worker and beat, matching target pins, the restricted worker
publisher/legacy roles, and an explicit same-database publisher URI
(`sslmode=verify-full`, `sslrootcert=/run/hookstride-db/ca.crt`).
The credential must be provisioned only on the isolated Celery worker;
the public API, beat, recovery runner, and database gateway must not
receive it. The plan never returns credential values. This is a
configuration check, not a substitute for the actual authenticated
publisher and Go API smoke tests on the production host.
