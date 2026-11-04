# Hookstride production release — November 2026

This checklist documents the production rollout from `backend-dev` and
`frontend-dev`. It does not itself deploy the Cloudflare frontend or publish a
PyPI package.

## Changes

- Backend: Control API, webhook destinations, ingress configuration, billing,
  MFA/security improvements, and standalone CLI.
- Frontend: Next.js/Vinext UI, Google sign-in/signup, dashboard, incoming
  setup guide, mobile responsiveness, developer documentation.
- Integration: one-step incoming event-rule source creation with a project-owned
  default destination and catch-all route.

## Release checks

1. Confirm CI, Next.js build/browser tests, cross-stack integration, CLI tests,
   packaging validation and Codex review are green on the exact release commit.
2. Verify Coolify database backups and check migration logs. Confirm `api`,
   `worker`, `beat`, `redis`, `migrate` status after deployment.
3. Test the production API: `/health/`, `/ready/`, Control API token auth, and
   per-project billing, destinations, events and delivery statistics.
4. Deploy the Next.js/Vinext Cloudflare Worker using the **production** worker
   configuration and approved production secrets. A GitHub merge alone does
   not guarantee that Cloudflare deployed the frontend.
5. Confirm Google OAuth production callback, login/signup, MFA recovery,
   dashboard permissions, billing and mobile navigation.
6. The current production Compose file keeps incoming webhooks disabled by
   default. Do not enable it until the ingress encryption key, outbound Squid
   egress proxy, network policy and provider-signature testing are ready.
7. Register the pending `hookstride-cli` PyPI Trusted Publisher and publish
   from a signed-off `cli-v0.2.0` tag on `main`; CLI publication is separate
   from deploying the API/frontend.

## Rollback

Use the prior known-good Coolify deployment and Cloudflare Worker version if
the release fails health, readiness, login, delivery, or tenant isolation checks.
Database migration rollback requires checking each migration's reversibility
and a tested backup. Do not silently revert data or reset project billing.
