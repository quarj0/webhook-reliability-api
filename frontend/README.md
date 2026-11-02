# Hookstride Next.js 16 frontend — staging only

This replacement UI is developed together with the modular Django backend under
`refactor/modular-backend-nextjs-staging` (draft PR #32). It does **not** deploy
to production. Current Django pages and all database migrations remain intact.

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

Use Node.js 22+. In `frontend/`:

```sh
cp .env.example .env.local
npm ci
npm run dev
```

Provide `HOOKSTRIDE_BACKEND_ORIGIN` (HTTPS for production builds),
`HOOKSTRIDE_SESSION_SECRET` (32+ unpredictable characters),
`NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN` (public backend gateway URL), and
`NEXT_PUBLIC_LEGACY_DASHBOARD_URL` (fallback).

In Django, configure `HOOKSTRIDE_FRONTEND_ORIGIN` to the **exact HTTPS origin**
of this frontend. The Paystack checkout callback uses that trusted origin.
Also configure `PAYSTACK_SECRET_KEY`, `WEBHOOK_INGRESS_ENABLED`,
`WEBHOOK_INGRESS_ENCRYPTION_KEY`, `RESEND_API_KEY`, and `AUTH_EMAIL_FROM`.
Do **not** reuse production provider keys in a staging environment.

```sh
npm run typecheck
npm run build
npm run e2e
```

CI runs both Python tests (Django checks, no migration drift, schema, lint,
unit tests, Docker image) and frontend checks (locked `npm ci`, TypeScript,
production build and Chromium browser smoke tests on desktop and mobile).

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

Do not merge PR #32, alter production routing or trigger a Coolify production
deployment until every gate passes.
