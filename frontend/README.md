# Hookstride Next.js 16 frontend — staging only

This Next.js frontend is maintained on **`frontend-dev`** (previously `dev`). The
separate Django development backend is maintained on **`backend-dev`**. Neither
development branch is production `main`; keep the production Django deployment
and database unchanged.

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
`HOOKSTRIDE_SESSION_SECRET` (32+ unpredictable characters),
`NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN` (public backend gateway URL), and
`NEXT_PUBLIC_LEGACY_DASHBOARD_URL` (fallback).

**Cloudflare dev UI deployments do not require Google OAuth credentials.**
The `hookstride-dev` Worker needs its existing
`HOOKSTRIDE_SESSION_SECRET` and the public site-origin binding, but not
`GOOGLE_OAUTH_CLIENT_ID` or `GOOGLE_OAUTH_CLIENT_SECRET`.
The development login UI hides Google sign-in; email-code login and MFA
remain available. Remove any placeholder Google variables on the dev Worker
and match `HOOKSTRIDE_PUBLIC_SITE_ORIGIN` to
`https://hookstride-dev.quarjoba.workers.dev`. The production Worker
continues to require real Google OAuth secrets and preserves Google login.
See `CLOUDFLARE_BETA.md` for the exact strict-config remediation.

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
For Cloudflare Git-connected builds, select the `frontend-dev` deployment branch;
see `CLOUDFLARE_BETA.md`.

## Frontend-owned styles

The Next.js application owns its styling in `src/app/globals.css`,
`src/styles/` and component stylesheets. Next.js and Vinext compile those
imports directly. CSS is not copied from backend templates, and no generated
static fallback stylesheet is required. Update the frontend source files
and verify the resulting computed styles on desktop and mobile, including
both themes and the deployed development Worker.

## Staging release gates (not yet cleared)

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

Do not merge development changes to `main`, alter production routing, or
trigger a Coolify production deployment until every gate passes.


### Login session metadata

The matching Django API and Cloudflare Worker use a dedicated
`HOOKSTRIDE_LOGIN_METADATA_SECRET` runtime secret (at least 32 random characters).
Dev and production use different keys. Do not reuse session encryption or OAuth
keys. Provision both sides before deploying the relay. It sends a fresh,
token-bound HMAC after verified email/Google/MFA sign-in or authenticator
session replacement. Only the trusted Cloudflare edge path can attest an
observed client IP; forwarding headers and Worker subrequests are not trusted.
An absent runtime key or a relay failure does not block otherwise valid login.
Device labels are user-agent hints, never identity or authentication factors.
Verify a real edge login and the session list before treating metadata as
available; older sessions cannot be reconstructed.
