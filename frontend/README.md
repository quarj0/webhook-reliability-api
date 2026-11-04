# Hookstride Next.js 16 frontend

The production site deploys from **`main/frontend`** to Cloudflare Workers at
`hookstride.voteeasy.net`. The existing Django service in Coolify becomes
API-only at `api.hookstride.voteeasy.net` and retains its existing database,
Redis and environment. Development remains separate on `frontend-dev` and
`backend-dev`. See `../docs/PRODUCTION_CUTOVER.md` for the release order.

## Features

- Passwordless login, authenticator MFA enrollment (QR and manual key), one-time
  recovery codes and HttpOnly encrypted control-token sessions.
- Accessible project overview and project creation for authorized workspace members.
- Tenant-scoped destinations, signing-secret rotation, payload/header delivery contracts,
  event/attempt history, delivery statistics, event replay and project usage.
- API-key issuance, user-selected expiry, rotation, revocation and deletion.
- Workspace member management, invitation issuance/revocation and Next.js invitation acceptance.
- Paystack checkout initiation, explicit provider verification and **project-separated**
  billing histories, without activating subscriptions from redirect parameters.
- Incoming source management, custom/Paystack/GitHub/Stripe verification secrets,
  event rules with JSON selectors, reference bindings and scoped registration credentials.

No client-side code receives provider secrets or control tokens. API calls use
the server-side Django proxy and HttpOnly encrypted cookies. Secrets issued once
are displayed to the requesting user only during the issuance response.

## Development

Use Node.js 22+ and the committed pnpm 11 lockfile. In `frontend/`:

```sh
cp .env.example .env.local
corepack enable
corepack prepare pnpm@11.28.7 --activate
pnpm install --frozen-lockfile
pnpm dev
```

Provide `HOOKSTRIDE_BACKEND_ORIGIN` (HTTPS for production builds),
`HOOKSTRIDE_SESSION_SECRET` (32+ unpredictable characters), and
`NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN` (public backend gateway URL).
`NEXT_PUBLIC_LEGACY_DASHBOARD_URL` is a development/migration fallback
and must not point production users to the removed Django templates.

In Django, configure `HOOKSTRIDE_FRONTEND_ORIGIN` to the **exact HTTPS origin**
of this frontend. The Paystack checkout callback uses that trusted origin.
Also configure `PAYSTACK_SECRET_KEY`, `WEBHOOK_INGRESS_ENABLED`,
`WEBHOOK_INGRESS_ENCRYPTION_KEY`, `RESEND_API_KEY`, and `AUTH_EMAIL_FROM`.
Do **not** reuse production provider keys in a staging environment.

```sh
pnpm run typecheck
pnpm run build
pnpm run build:vinext
pnpm run e2e
```

Development CI checks backend and frontend changes independently. Frontend CI
uses pnpm, TypeScript, Next.js/Vinext builds, and desktop/mobile browser tests.
For Cloudflare Git-connected **production** builds, select `main` with
root directory `frontend`, **leave the Build command empty**,
and set the Deploy command to `pnpm deploy:vinext`.
The Vinext deployment command builds the application automatically. Set the production Cloudflare
Git build variable `HOOKSTRIDE_CF_WORKER_NAME=hookstride`; this ensures
both the build and deployment use the production API origin and Worker.
The development Worker continues using `hookstride-dev`.
For the separate beta Worker use `frontend-dev`; see `CLOUDFLARE_BETA.md`.

## Production release gates

The Chromium tests use mocked browser responses for OTP/MFA screen flows;
the Django suite separately tests the real authentication and payment contracts.
These are useful checks but **not** a substitute for a live cross-service
staging test.

Before merging, deploy **separate staging instances** (with independent DB,
Redis namespace, Resend configuration and Paystack test keys), then verify:

1. Complete a real Next.js email-code + MFA signup and sign-in, recovery-code login,
   account logout and expiry behavior, on desktop and mobile.
2. Create projects, invite/accept/revoke workspace users and check role restrictions
   across accounts and projects.
3. Configure destinations and incoming providers. Send signed staging events,
   inspect attempts and test a controlled replay; prove another project cannot
   see or mutate the resources.
4. Run a Paystack **test-mode** checkout and callback, verify an unpaid and paid
   transaction and prove staging and production project references never mix.
5. Validate env, HTTPS, cookies, DNS, deployment health, security headers,
   rate limits and full responsive UI parity without changing the live Django site.
6. Confirm all green CI checks, review findings resolved and user approval.

Do not merge an API-only cutover PR until the production Cloudflare Worker
and the replacement API domain are provisioned. Merging to `main` can trigger
Coolify auto-deployment and remove Django's legacy page routes.
See `../docs/PRODUCTION_CUTOVER.md` for the precise handoff.
