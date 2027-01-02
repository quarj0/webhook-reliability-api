# Production API release: validation and rollback gates

This runbook documents evidence and acceptance tests. It does not install a
controller, prepare real containers, authorize a switch, or enable Coolify
auto-deploy. Do not use the staging release scripts against production.

## Read-only baseline

Retain the current healthy managed Traefik target. There are three distinct
identities: the active target of the managed `api.hookstride.com` router, the
stock Coolify Compose API, and the next immutable candidate. A healthy Compose
container or HTTP 200 does not establish which image answers publicly. Returning
control to the stock router by deleting the managed file is not rollback.

The root operator may run [production-cutover-preflight.sh](../scripts/ops/production-cutover-preflight.sh)
in a private Coolify host session. Reuse current verified evidence if neither
configuration nor containers have changed. The script checks the stock Compose
API/network, the Coolify file provider and directory permissions, and public
and local HTTPS health. It does not identify or validate the managed route
target. Separately record the managed router's exact hostname/rule, priority,
service and file fingerprint, target container identity and revision, and
matching production network. Confirm the target with cache-bypassed origin and
public probes. Collect only revision/digest and pass/fail results; never copy
Docker environment, response bodies, auth tokens, or credential-bearing URLs
into logs.

## Before enabling a production controller

1. Accept only the exact current `main` commit after all required tests and the
   isolated production Docker rehearsal passed. The tested-image workflow must
   publish an immutable GHCR candidate and matching receipt. Verify workflow
   identity, success, run/attempt, commit, artifact hash and image digest with
   the candidate verifier. A receipt is not deployment evidence. Reject a
   stale or mutable image even if its tag looks correct.
2. Confirm the actual active managed target and retain its exact route bytes,
   revision and container as rollback baseline. Verify backup/restore evidence,
   origin access, TLS and that candidate and rollback use the same approved
   Postgres and cache. Compare the production runtime contract privately.
   Abort on unknown config, ambiguous container identity, missing network,
   pending transaction or competing deploy ownership.
3. Keep the stock Coolify replacement path disabled while a managed controller
   owns the application. Do not start duplicate workers to validate a web
   candidate. Candidate, switch, drain, rollback and cleanup are separate steps.
   Validate the independent Go route and ownership as well as Django.
4. For additive billing schema changes, follow the
   [billing snapshot rollout](PRODUCTION_BILLING_SNAPSHOT_ROLLOUT.md). Rehearse
   against disposable PostgreSQL; do not activate the USD catalog in this
   release. Keep the nullable snapshot column on rollback. Before traffic can
   produce new snapshot-backed purchases, establish a snapshot-aware rollback
   target; if the only available fallback ignores purchase snapshots, do not
   rely on it for normal traffic rollback once purchases can be written. A
   separate catalog activation must validate all writers, freeze initialization
   while keeping verification and callbacks available, and prove legacy
   references are safe to settle. Never guess terms from charge amount.

## Isolated acceptance matrix

Run this matrix on synthetic data, without production Docker access or secrets.

| Case | Required evidence |
| --- | --- |
| Managed and stock are both healthy | Validation identifies the managed target; proposed rollback preserves exact managed bytes and does not detach it. |
| Stale commit, wrong workflow/attempt, missing receipt, or wrong digest | Refuse before container start or route writes. |
| Invalid router/TLS or network, path/link/ownership mismatch, unknown journal, concurrent deploy | Refuse; neither route nor containers are modified. |
| Dry-run with valid fixture | Propose exact candidate/rollback identifiers and route fingerprint with no writes, pulls, starts, stops, or migrations. |
| Interrupted before route write, after write, and during acceptance | Journal plus observed route distinguish states. Checked recovery restores previous managed bytes, or refuses an unexpected third state without teardown. |
| Local readiness passes but public auth, revision, Django, or independent Go fails | Stop the switch and confirm recovery against the previous revision. A cached 200 or blank/mismatched slot marker is not success. |
| Rollback cannot be verified | Preserve both containers and journal; stop, alert operator, and make no blind retry. |
| Successful switch with in-flight requests | Verify consecutive identity-aware checks locally and publicly, then prove drain; do not stop the previous target or hand off workers early. |
| Billing migration and checkout rollback | Additive migration preserves old rows, valid snapshots survive a snapshot-aware fallback, and duplicate settlements/refunds are safe. The old price remains unchanged. |

A production switch is a separate operation after this checklist is satisfied.
The controller should hold an exclusive lock, compare the route fingerprint
again under the lock, persist a recoverable journal before atomically replacing
the managed file, and run bounded, cache-bypassed readiness and identity probes
through local Traefik and the public service. Keep previous route and container
until drain and rollback have both been demonstrated.
