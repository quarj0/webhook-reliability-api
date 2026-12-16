# Release 2 private production Go infrastructure

This is a separate private candidate, not a replacement for the live Django Compose
application or managed rollout controller. Do not deploy it from a branch push.
The production API and all Django workers remain unchanged during preparation.

## Prerequisites

- Verify exact candidate CI and immutable Go/Django image digests; the existing
  production receipt currently covers Django only. Extend receipt verification
  to Go before deploying these images.
- Run the read-only `audit_go_production --expected-database DATABASE` command
  against the actual production control database with the candidate code.
- Use the existing production PostgreSQL database, with separate schemas,
  distinct restricted worker credentials, and full certificate verification.
  Do not create a second database or reuse the staging authority identity.
- Provision the Go schema and reviewed authority SQL separately. The staging
  bootstrap is not valid for production. Role grants and attestation, schema
  owner/API privilege separation, and actual worker binary verification remain
  required before starting the private candidate.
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
