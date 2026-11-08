# Hookstride frontend on Cloudflare Workers

Use the isolated `frontend-dev` instructions for beta, or the explicit
production target below for `main`. The production Worker is
`webhook-reliability-api`; the beta Worker is `hookstride-dev`.

## What is already committed

- The Django-template-parity Next.js frontend and Django backend changes were integrated into `frontend-dev` (previously `dev`) via PR #34.
- The static browser stylesheet is generated from the Django design and checked in.
- The original Next.js build/test suite is retained.

## Package manager and deployment

This beta frontend follows the working Marketlift `dev` build configuration (the Hookstride Git branch is `frontend-dev`):

- `packageManager: "pnpm@11.28.7"` and a committed `pnpm-lock.yaml`.
- `pnpm run build:vinext` builds Cloudflare Worker output with Vite.
- `pnpm run deploy:dev:vinext` calls `vinext-cloudflare deploy` through the isolated `hookstride-dev` worker configuration.
- `pnpm run deploy:prod:vinext` calls `vinext-cloudflare deploy` through the production Worker configuration.
- Uses the current Vinext Cloudflare integration (as tested on Marketlift), with **no separate Wrangler install step**.
- A plain `pnpm deploy:vinext` targets production. Beta deployments must use
  the explicit `pnpm run deploy:dev:vinext` script.

From `frontend/`:

```bash
corepack enable
corepack prepare pnpm@11.28.7 --activate
pnpm install --frozen-lockfile
pnpm run typecheck
pnpm run build:vinext
pnpm run deploy:dev:vinext
```

Never commit local secrets (`.env.local`, `.dev.vars`) or point the beta deployment at a production Worker.

## Cloudflare Workers Builds (Git-connected)

**Beta deployment:** After renaming `dev` to `frontend-dev`, update the connected Git build branch in Cloudflare Workers & Pages to `frontend-dev`. Otherwise future frontend commits will not deploy automatically. The Worker name and URL remain unchanged.

1. In Cloudflare, create **a new Worker** with Git integration; choose the private GitHub repository `quarj0/webhook-reliability-api`.
2. Set the **deployment branch to `frontend-dev`** (not `main`). For a monorepo, set the root directory to **`frontend`**.
3. Build command: `pnpm run build:vinext`.
4. Deploy command: `pnpm run deploy:dev:vinext`. Do not use `pnpm run dev:vinext` here; that starts a local Vite development server and is not a deployment command.
5. Use your **new beta Worker name**, not the production Django Worker or existing production hostname.
6. The nonsecret API origin bindings are defined in `cloudflare.config.ts`,
   and automatically point to `https://api-dev.hookstride.com`.
   Verify that hostname is routed to the **development** API before testing.
   In the **beta Worker** configure these runtime secrets and optional values:
   - `HOOKSTRIDE_SESSION_SECRET`: **required** secret, at least 32 random characters.
     The Worker explicitly declares it with `bindings.secret()`; keep its value
     only in Cloudflare, never in Git. Set it before deployment.
   - `NEXT_PUBLIC_LEGACY_DASHBOARD_URL`: optional legacy fallback.
   - `HOOKSTRIDE_PUBLIC_API_ORIGIN` and `HOOKSTRIDE_BACKEND_ORIGIN` are
     source-controlled text bindings; do not override them with production values.
   - `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`:
     **required encrypted Worker secrets**. Because both are declared with
     `bindings.secret()`, the beta deploy intentionally fails if either
     is missing, even when Google sign-in is not part of a given test.
     Credentials configured on the Django backend do not automatically
     become Cloudflare Worker secrets.
   - Google OAuth derives its callback from the existing
     `HOOKSTRIDE_PUBLIC_SITE_ORIGIN` Worker binding; an additional
     `HOOKSTRIDE_GOOGLE_REDIRECT_URI` Worker variable is not required.
   - Any additional variables your backend integration requires; use `frontend/.env.example` as the checklist.
7. In **Cloudflare Workers & Pages → hookstride-dev → Settings →
   Variables and Secrets**, verify all three names exist with the **Secret**
   type: `HOOKSTRIDE_SESSION_SECRET`, `GOOGLE_OAUTH_CLIENT_ID` and
   `GOOGLE_OAUTH_CLIENT_SECRET`. Add any missing secrets to the existing
   **development Worker**, save and deploy. Do not put them in Git, Cloudflare
   Git **Build variables and secrets**, `NEXT_PUBLIC_*` values, or logs.
   Never use placeholder values to bypass the required-secret check.
8. Register the exact beta callback URI
   `https://hookstride-dev.quarjoba.workers.dev/api/auth/google/callback`
   on the corresponding Google Cloud OAuth web client, with
   `https://hookstride-dev.quarjoba.workers.dev` as its permitted origin.
   The **same development OAuth client ID and corresponding secret** must
   also be configured on the `backend-dev` Coolify service. Do not reuse a
   production-only client or register the API host as the frontend callback.
9. Verify the source-controlled dev API origin is reachable before deploying:
   `https://api-dev.hookstride.com/health/`. The config currently uses
   `api-dev.hookstride.com`; if your backend is still on
   `api-dev.hookstride.voteeasy.net`, reconcile the checked-in binding and
   live Worker settings together **after verifying DNS/TLS**. Never route
   development authentication or writes to production by accident.
10. Prefer the Cloudflare Dashboard for updating Worker secrets. Some
    `cf workers secrets update` versions have had reports of removing other
    secrets; verify that `HOOKSTRIDE_SESSION_SECRET` remains present and
    unchanged. No standalone Wrangler installation is needed.
11. Confirm the Worker works at its `workers.dev` URL before assigning another
    beta hostname. Retry `pnpm run deploy:dev:vinext` after secret setup.
12. Keep the Cloudflare Git deployment branch set to **`frontend-dev`**;
    production `main` is not updated.

**Important**: the frontend alone does not create an isolated staging Django backend. Pointing beta frontend requests at production would mutate production project data during billing, events and credential testing. Use a staging backend and test payment credentials when possible.

## Local manual deploy (alternative)

If you prefer to deploy directly from Ubuntu after authenticating with Cloudflare:

```bash
cd ~/webhook-reliability-api/frontend
pnpm run build:vinext
pnpm run deploy:dev:vinext
```

The beta Worker name and account in your local Cloudflare settings must match this target before deployment.

## Production deployment from `main`

For the production frontend Worker, configure its Cloudflare Workers Git
integration with branch **`main`** and root directory **`frontend`**:

1. Build command: `pnpm run build:vinext`.
2. Deploy command: `pnpm deploy:vinext` (or `pnpm run deploy:prod:vinext`; never `pnpm run dev:vinext`).
3. The script explicitly targets Worker `webhook-reliability-api`; the config
   rejects a different Worker name and binds backend/API traffic to
   `https://api.hookstride.com`. It also keeps `workers_dev` and
   preview URLs disabled and uses the existing Worker compatibility date.
   Both `www.hookstride.com` and `hookstride.com` are declared in the same
   order as the existing remote Worker routes for strict config matching. Set a
   Cloudflare 301 Redirect Rule for `www` to the apex hostname.
4. Configure `HOOKSTRIDE_SESSION_SECRET` (32+ random characters),
   `GOOGLE_OAUTH_CLIENT_ID`, and `GOOGLE_OAUTH_CLIENT_SECRET` as encrypted
   Cloudflare Worker secrets. The Google callback derives from the production
   `HOOKSTRIDE_PUBLIC_SITE_ORIGIN` and becomes
   `https://hookstride.com/api/auth/google/callback`; register this exact URI
   with Google Cloud. Never commit credentials. Configure legal details and
   other required values separately for this production Worker.
5. Keep Cloudflare's strict config check enabled. If it reports a remote/local
   config mismatch, reconcile the Worker's Dashboard settings with
   `cloudflare.config.ts` and review any new bindings (including the static
   assets binding) before retrying; do not bypass the check without reviewing
   every difference.
6. Confirm the production hostname, backend allowlists, OAuth callback, and
   required release/security checks before enabling the Git deployment.

This deploys the frontend Worker only; it does not deploy or alter the Django
backend or enable inbound webhook processing.

## Diagnosing HTTP 503 on email signup

The frontend's `/api/auth/start` route calls the Django
`/control/v1/auth/email/start/` endpoint. If the Next.js handler cannot
read its backend binding or `fetch` throws before receiving an HTTP response,
the browser receives `AUTH_BACKEND_UNREACHABLE` with HTTP 503. Inspect
`hookstride-dev` Worker logs for the `[hookstride] email-code start proxy failure`
event. This logger never prints the user's email, OTP, or token.

The backend's `/health/`, `/ready/`, and `/status/` returning 200 confirms
backend health but does **not** verify the Cloudflare-to-Django network path.
After verifying backend routing, test signup again. If Django responds
`Email verification is not configured.`, set its separate `backend-dev`
`RESEND_API_KEY` and verified `AUTH_EMAIL_FROM` values in Coolify.

## Beta acceptance checks

Test light/dark persistence, hamburger navigation, docs code styling, login/signup including Google OAuth and MFA, projects and role permissions, destinations and signing secrets, API-key lifecycle, events and replays, team invitations, and **project-scoped** Paystack billing. Compare desktop and mobile screens side-by-side with Django production templates.
