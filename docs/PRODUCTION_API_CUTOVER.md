# Hookstride API: production cutover gates

Production uses a Coolify-managed Docker Compose application. Its generated
container names do not change how Compose replaces services. Do not use an
ordinary Coolify redeploy as the traffic switch, enable its dormant push
deployment, or repurpose the staging-only controller.

## Read-only baseline

From a private root session on the existing Coolify host, run
`bash scripts/ops/production-cutover-preflight.sh` from a trusted checkout.
This checks the single existing production API, the shared proxy network,
Traefik's dynamic files, public health and direct local Traefik readiness. It
does not display environment variables, run migrations or modify the host.
A failure means stop and establish the actual topology; do not alter filesystem
ownership, skip TLS or open a firewall to silence the check.

Record the current deployed app revision and old API image ID, the exact
candidate commit and image digest, the proxy topology, a verified recent
backup/restore receipt, current PostgreSQL migration plan, and abort owner.
A frontend-only main merge need not rebuild the candidate API if the backend,
dependencies, Dockerfile and deployment runtime inputs are byte-identical.

## CI candidate receipt

A successful `main` push can produce a private GHCR candidate and a
`hookstride-production-candidate-<run>-<attempt>` Actions artifact. The
registry digest is for the same Django image that passed the disposable
production topology rehearsal. The receipt is **not** deployment approval
or proof that any production service was updated. Keep the GHCR package
private and grant only the release host pull access.

The host controller independently verifies the current same-repository `CI`
push, successful run and attempt, disposable Docker rehearsal, and private R2
receipt against the checksum in the exact Docker job log. It compares runtime
changes with the verified serving revision. Frontend-only and controller-only
changes leave the serving slot in place. Only the web modules listed in
`production_deploy_orchestration.py` are eligible for automatic API-only
rollout. Shared code, migration, and worker changes require a separate release
plan. The CI runner stays separate from production Docker, Traefik, and data.

The read-only validator in `scripts/ops/production_candidate_admission.py`
checks the exact main revision, workflow, run, Docker rehearsal, and artifact
digest. The host integration must retrieve metadata from the authenticated
GitHub API itself, including jobs from the exact attempt endpoint and archive
metadata from the same run. It must not trust uploaded copies of that
metadata. For read-only commissioning, invoke
`python3 scripts/ops/verify_production_candidate.py RUN_ID` from a trusted
checkout with `HOOKSTRIDE_GITHUB_READ_TOKEN` supplied by a private host
credential mechanism. Scope the token to this repository with Actions and
Contents read. The verifier fetches and checks the artifact itself, never
forwards the GitHub token to artifact storage, and prints only the verified
revision and digest. It does not read application secrets or change routes.
Check main again immediately before a future traffic switch; this read-only
result proves only what main and CI showed at the verification time.

## Host controller

Install the controller and its Python imports as a root-owned copy of one
reviewed revision under `/opt/hookstride-api-rollout`. Install the service and
timer from that revision while they are stopped.

```bash
install -o root -g root -m 0755 -d /opt/hookstride-api-rollout
install -o root -g root -m 0644 scripts/ops/{production_deploy_host,production_deploy_shadow,production_deploy_orchestration,production_deploy_private,production_route_transaction,discover_production_candidate,verify_production_candidate,production_candidate_admission,production_receipt_r2}.py /opt/hookstride-api-rollout/
install -o root -g root -m 0644 deploy/production/hookstride-api-rollout.{service,timer} /etc/systemd/system/
systemctl daemon-reload
```

Use Python 3.11 or newer, the local Docker CLI, curl, and AWS CLI v2.
Put `HOOKSTRIDE_GITHUB_READ_TOKEN`,
`HOOKSTRIDE_RELEASE_R2_ENDPOINT`, `HOOKSTRIDE_RELEASE_R2_BUCKET`,
`HOOKSTRIDE_RELEASE_R2_READ_ACCESS_KEY_ID` and
`HOOKSTRIDE_RELEASE_R2_READ_SECRET_ACCESS_KEY` in the root-only
`/root/.config/hookstride/api-rollout.env`. Use the private release bucket and
read-scoped credentials. Configure root's Docker client for private GHCR pull.
The service reads credentials from the environment file at runtime.

Run `production_deploy_host.py` without arguments in the private host
credential environment for a shadow check. It reports the full serving SHA
and the decision after origin and public checks. Once the isolated rehearsal,
host layout, and shadow checks pass, `systemctl enable --now
hookstride-api-rollout.timer` starts polling. The first poll waits five
minutes. Leave the legacy Coolify deployment workflow disabled. Wait for the
next eligible main push to exercise the live rollout.

The timer takes `/root/.config/hookstride/production-traffic-cutover.lock`
before any staging, route write, or recovery. Manual writers must stop the
timer and acquire that same lock before touching the managed route. The
controller holds the lock through R2 verification, private readiness and
schema compatibility checks, and two matching origin and edge probe rounds.
It verifies `/ready/` returns 200 and `/api/v1/events/` returns 401 without
credentials, both with the expected release header. The full serving SHA
comes from the pinned container's inspected label. The controller never runs
a migration or starts a second worker or scheduler. It retains the old slot
for rollback.

Inspect `journalctl -u hookstride-api-rollout.service` after the first real
rollout. Confirm `result=switched served_revision=FULL_SHA` and repeat the
read-only origin and public API probes. An interrupted switch is reconciled by
`--recover` under the same lock, without GitHub or R2 access. The service also
runs recovery on exit. An uncommitted candidate is rolled back to the exact
saved route bytes. Terminal journals are archived next to the lock. A failed
slot with a rollback receipt requires operator review before reuse. Keep both
slots if rollback cannot be verified. Retire old capacity only after the
observation window and request drainage are confirmed.

### Check the deployed revision

From an operator-controlled repository containing both exact commits, run
`python3 scripts/ops/production_runtime_diff.py REPO DEPLOYED_SHA CANDIDATE_SHA`
with the actual live API revision and the separately verified candidate SHA.
Only a byte-identical or frontend-only Git tree difference is skippable; the
latter requires the reviewed Docker context exclusions. If a backend change
waited through a newer frontend commit, it still requires release. Never use
the previous GitHub commit as a substitute for the live revision, and treat
a missing, divergent or ambiguous deployed revision as an operator stop.

## Commissioning and rollback

1. Keep normal Compose redeployment fenced. Establish a separate private API
   slot using the pinned image and current approved production configuration,
   network boundaries and existing PostgreSQL/Redis. Do not start a second
   scheduler or claim authority over webhook jobs or consumers. No public
   hostname/port on the candidate during preflight.
2. Check backward-compatible migration evidence on a disposable PostgreSQL
   database with both exact app images. Separately get a production read-only
   migration plan and backup evidence. No downgrade on routine app rollback.
3. On the production host, verify direct candidate readiness, existing control
   API access with a short-lived scoped operator credential, and any critical
   routes before writes or routing. Verify actual drainage and worker
   compatibility; HTTP readiness alone does not prove webhook delivery.
4. Use a production-reviewed, journaled Traefik traffic switch that retains the
   existing route and both healthy containers. Continuously probe public API
   readiness and a non-mutating authenticated path through the edge. On errors,
   return to the original route, keep the schema, and verify the restored path.
5. After a clean observation window, retire the old API only after drain is
   proven. Record the production smoke results, versions and rollback evidence.
   Production is not commissioned until the live switch and its checks pass.

The private rehearsal covered HTTP readiness/profile, signed intake, routing
and payload preview on disposable services. Its success is not evidence of
production TLS, production credentials or actual webhook receiver delivery.
