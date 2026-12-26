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

The production host controller must independently verify the same-repository
`CI` push, successful conclusion, run and attempt, latest or explicitly
authorized main revision, and complete digest receipt. Compare backend
runtime inputs against the actual deployed revision, not just the last
commit. Do not switch traffic for frontend-only changes. The root-owned
controller, host credentials, database gates, worker drainage, and rollout
receipt are not provided by the candidate publisher. Do not attach the
production Docker socket, proxy, or database to the CI runner.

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

## Public runtime identity

The installed controller must recognize both historical and privacy-preserving
dual-runtime route models before the first privacy rollout. The historical
model remains available for the exact launch/rollback journal. A new
ordinary runtime rollout attaches a response-header middleware to the public
Go router only: it removes the implementation marker and retains the release,
managed ingress, and native setup capability headers. The private Go
health/authorization checks still require the internal Go marker. Origin and
edge probes require the exact release and require the appropriate marker
presence (historical model) or absence (privacy model); they do not trust a
status code alone.

Install only a reviewed compatible host controller while the rollout service
is inactive, verify the currently serving historical route in shadow mode,
then allow the ordinary verified runtime rollout. Never overwrite the live
route to edit headers or re-run the initial schema commissioning. The
disposable Traefik rehearsal checks a representative explicitly versioned
release, not the production host's installed Traefik version. Verify actual
origin and edge results after rollout. The public health response body retains
its legacy runtime field during the first phase for published client
compatibility; remove it only after compatible clients and verification
tools have been released.
