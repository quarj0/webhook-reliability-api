# Hookstride frontend on Cloudflare Workers

Use the isolated `frontend-dev` instructions for beta, or the explicit
production target below for `main`. The production Worker is
`webhook-reliability-api`; the beta Worker is `hookstride-dev`.

## What is already committed

- The Django-template-parity Next.js frontend and Django backend changes were integrated into `frontend-dev` (previously `dev`) via PR #34.
- Next.js owns the CSS source; Next.js/Vinext compile the styles directly, without a generated fallback asset or backend stylesheet synchronization.
- The original Next.js build/test suite is retained.

## Package manager and deployment

This beta frontend follows the working Marketlift `dev` build configuration (the Hookstride Git branch is `frontend-dev`):

- `packageManager: "pnpm@11.28.7"` and a committed `pnpm-lock.yaml`.
- `pnpm run build:vinext` builds Cloudflare Worker output with Vite.
- `pnpm run deploy:dev:vinext` selects `vinext-cloudflare deploy --env dev` explicitly for the isolated `hookstride-dev` Worker. Vinext defaults to **production build mode** without this flag, even when the Worker name is `hookstride-dev`. The mode is distinct from the production deployment target.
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

**Beta deployment:** In Cloudflare Workers & Pages, open **hookstride-dev → Settings → Build → Branch control** and set the connected Git **production branch for this dev Worker** to `frontend-dev` (not `main`). That setting selects which commit Cloudflare checks out; putting `dev` in the deploy command does **not** change the Git branch. The separate production Worker must continue building `main`. The Worker name and URL remain unchanged.

The `deploy:dev:vinext` preflight now prints the Cloudflare Git branch and abbreviated commit SHA, and rejects an unexpected branch. If its message never appears in a build log, first check that Cloudflare is actually building a commit containing this script. The source revision is also available as `WORKERS_CI_COMMIT_SHA` in Cloudflare Builds. The Vinext deployment should show `Deploying Build Output in mode: dev` rather than `mode: production`; the latter is a **build mode**, not proof of a production Worker deployment.

1. In Cloudflare, create **a new Worker** with Git integration; choose the private GitHub repository `quarj0/webhook-reliability-api`.
2. Set the **deployment branch to `frontend-dev`** (not `main`). For a monorepo, set the root directory to **`frontend`**.
3. Build command: `pnpm run build:vinext`.
4. Deploy command: `pnpm run deploy:dev:vinext` (includes explicit `--env dev` and branch preflight). Do not use `pnpm run dev:vinext` here; that starts a local Vite development server and is not a deployment command.
5. Use your **new beta Worker name**, not the production Django Worker or existing production hostname.
6. The nonsecret API origin bindings are defined in `cloudflare.config.ts`,
   and automatically point to `https://api-dev.hookstride.com`.
   Verify that hostname is routed to the **development** API before testing.
   In the **beta Worker** configure these runtime secrets and optional values:
   - `HOOKSTRIDE_SESSION_SECRET`: **required** secret, at least 32 random characters.
     The Worker explicitly declares it with `bindings.secret()`; keep its value
     only in Cloudflare, never in Git. Set it before deployment.
   - `HOOKSTRIDE_LOGIN_METADATA_SECRET`: independent paired runtime secret
     (at least 32 random characters). Set the identical value in the development
     Django API environment and the `hookstride-dev` Worker. No Git build
     variable or dashboard/plan toggle is needed; current `cf` deploy retains
     the encrypted optional binding automatically. IP observations stay unknown
     until the matching secret is installed and a fresh session is issued.
   - `NEXT_PUBLIC_LEGACY_DASHBOARD_URL`: optional legacy fallback.
   - `HOOKSTRIDE_PUBLIC_API_ORIGIN` and `HOOKSTRIDE_BACKEND_ORIGIN` are
     source-controlled text bindings; do not override them with production values.
   - Google sign-in on beta requires a **separate development Google OAuth
     web client**. Store its `GOOGLE_OAUTH_CLIENT_ID` and
     `GOOGLE_OAUTH_CLIENT_SECRET` as encrypted runtime secrets on
     `hookstride-dev` and configure the matching pair in the development
     Django API. Do not reuse the production client or its secrets.
     The dev build does not require these optional bindings; the deployment
     tool preserves encrypted runtime secrets. Without the pair, the Google
     entry point fails closed and email-code sign-in remains available.
   - Keep `HOOKSTRIDE_PUBLIC_SITE_ORIGIN` as the non-secret text binding
     `https://hookstride-dev.quarjoba.workers.dev`. Its exact value selects
     the dev-only OAuth callback and prevents staging from being indexed;
     do not remove it to silence a strict-deploy warning.
   - Any additional variables your backend integration requires; use
     `frontend/.env.example` as the checklist.
7. If Google OAuth is commissioned in development, register the exact
   authorized redirect URI
   `https://hookstride-dev.quarjoba.workers.dev/api/auth/google/callback`
   with the development Google web client. If the consent screen is in
   testing mode, allow only the intended QA accounts. Do not copy production
   credentials or add unrelated redirect origins. Remove any old plaintext
   placeholders instead of treating them as a valid client.
8. Verify both sides: Google should redirect to its account selection with
   the development callback, and Django must verify the ID-token audience
   against the same development client. Verify a disposable existing QA
   account and MFA separately; a redirect alone does not prove complete login.
9. Verify the development API origin before deployment:
   `https://api-dev.hookstride.com/health/`. If your actual backend still
   uses `api-dev.hookstride.voteeasy.net`, reconcile the source-controlled
   binding and remote Dashboard **after verifying DNS/TLS**. Never route
   development requests to the production API.
10. Keep Cloudflare strict configuration checks enabled. If a new mismatch
    appears, resolve the differences in Worker settings rather than forcing
    deployment. No standalone Wrangler installation is needed.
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
`/control/v2/auth/email/start/` endpoint. If the Next.js handler cannot
read its backend binding or `fetch` throws before receiving an HTTP response,
the browser receives `AUTH_BACKEND_UNREACHABLE` with HTTP 503. Inspect
`hookstride-dev` Worker logs for the `[hookstride] email-code start proxy failure`
event. This logger never prints the user's email, OTP, or token.

The backend's `/health/`, `/ready/`, and `/status/` returning 200 confirms
backend health but does **not** verify the Cloudflare-to-Django network path.
After verifying backend routing, test signup again. If Django responds
`Email verification is not configured.`, set its separate `backend-dev`
`RESEND_API_KEY` and verified `AUTH_EMAIL_FROM` values in Coolify.

## Diagnosing a false unavailable public status

If `https://api.hookstride.com/status/` returns `operational` but
`https://hookstride.com/api/public-status` reports `backend_request_failed`,
check the `X-Hookstride-Status-Route-Version` response header. Version `3`
used `fetch(..., { redirect: "error" })`. Cloudflare Workers rejects that
option before making any network request; its supported modes are `follow`
and `manual`. Backend health and valid origin bindings cannot fix that error.

Version `4` uses `manual` and explicitly rejects 3xx responses without
following their Location. Deploy the updated frontend Worker using the
production deployment procedure above; no backend redeploy or origin change
is needed for this fix. Confirm the header is `4` and the public status
matches the backend after deployment. A version `4` request failure still
requires checking Worker-to-backend connectivity and the four-second timeout.

Run `node --test tests/runtime/public-status.test.mjs` in `frontend/` to
exercise the actual route with the pinned Cloudflare runtime, including
redirect rejection, degraded health, malformed responses, timeouts, and caching.

## Beta acceptance checks

Test light/dark persistence, hamburger navigation, docs code styling, login/signup including Google OAuth and MFA, projects and role permissions, destinations and signing secrets, API-key lifecycle, events and replays, team invitations, and **project-scoped** Paystack billing. Verify the frontend design and computed styles on desktop and mobile against the deployed Worker.
