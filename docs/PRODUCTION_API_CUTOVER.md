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
