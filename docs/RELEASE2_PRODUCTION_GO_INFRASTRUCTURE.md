# Release 2 private production Go infrastructure

This is a separate private candidate, not a replacement for the live Django Compose
application or managed rollout controller. Do not deploy it from a branch push.
The production API and all Django workers remain unchanged during preparation.

## Prerequisites

- Verify exact candidate CI and immutable Go, Go egress proxy and Django image
  digests. The separate Go receipt is published only by a successful exact main
  push using the existing private R2 release transport. The trusted read-only
  verifier accepts it only with matching successful job evidence and checksum:
  `python scripts/ops/verify_production_candidate.py RUN_ID --kind go`.
  Use the returned `images.go` and `images.go_egress` as the two Go image
  references, alongside the independently verified Django receipt for the same
  revision and attempt. Never build a runtime image on the deployment host.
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
  Its worker grants are explicit; it creates an API login with no application
  grants, installs no passwords, and does not attest the worker. API grants,
  schema owner/API privilege separation, tested restricted credentials and
  actual worker binary verification remain required before starting the candidate.
  Do not apply the rendered SQL to a live database merely because rendering succeeds.
- Inspect existing Docker subnets and reserve the two private bridges; create
  the external Go private bridge as an internal network. Verify its actual
  isolation on the host. Supply the verified database hostname, CA and network.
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
