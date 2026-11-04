# Hookstride: existing Coolify API + Cloudflare frontend

## Architecture (no new production backend)

- Website: `https://hookstride.voteeasy.net` → production Cloudflare Worker `hookstride`, built from `main/frontend`.
- API: `https://api.hookstride.voteeasy.net` → **existing** production Coolify resource, built from `main`.
- Development environments `frontend-dev` and `backend-dev` keep their own Cloudflare Worker, Coolify resource, PostgreSQL and Redis.
- Keep the production `DATABASE_URL`, `DJANGO_SECRET_KEY`, Redis volume, existing Google/Paystack/Resend credentials, and deployed Celery setup. Do not reuse the dev Compose PostgreSQL database.
- The API-only routes already exist in `config/api_urls.py`. Production now uses them through `config/urls.py` when `DJANGO_DEBUG=0`. `config/settings.py` and the existing `HOOKSTRIDE_API_DEV` development switch are preserved. Legacy Django template routes remain temporarily available for old DEBUG-mode regression tests, not to the production website.

## Existing Coolify resource: only additions/changes

Do **not** create another Coolify application or database. Add `https://api.hookstride.voteeasy.net` to the **existing** Coolify `api` service (port 8000), while retaining the old host during the transition. After DNS/TLS is ready, update the existing Coolify variable to include the new host:

```dotenv
DJANGO_ALLOWED_HOSTS=api.hookstride.voteeasy.net,hookstride.voteeasy.net
HOOKSTRIDE_FRONTEND_ORIGIN=https://hookstride.voteeasy.net
```

Keep the current `DATABASE_URL`, `DJANGO_SECRET_KEY`, `PAYSTACK_SECRET_KEY`, `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `RESEND_API_KEY`, `AUTH_EMAIL_FROM`, etc. unchanged. Later, after verifying that nothing calls the old Django hostname, remove `hookstride.voteeasy.net` from `DJANGO_ALLOWED_HOSTS`.

The existing `docker-compose.coolify.yml` retains its `api`, `migrate`, `worker`, `beat`, Redis and production DB connection. The only additions are a private production Squid service, its internal worker-to-proxy network, and the new frontend and ingress configuration values. Squid's production subnet `10.240.242.0/29` must be checked against existing Docker networks before deploying on the VPS (dev uses `10.240.241.0/29`). No public proxy port is exposed.

The inbound gateway is left off by default. When ready to enable after validating Squid, set on Coolify:

```dotenv
WEBHOOK_INGRESS_ENABLED=1
WEBHOOK_INGRESS_ENCRYPTION_KEY=<URL-safe base64 encoding of 32 random bytes>
```

The proxy origin `WEBHOOK_EGRESS_PROXY=http://egress-proxy:3128` is provided internally by Compose, **not** a public URL or external secret. The existing production DB is external, so the worker still needs outbound DB connectivity. Unlike the isolated dev worker, the production worker's network is **not** fully outbound-isolated: the application uses Squid for webhook deliveries but the worker also has ordinary network egress for Neon. Do not claim complete network-level SSRF isolation from this change alone; test the network, ACLs and production threat model before enabling ingress.

## New Cloudflare production Worker settings

Use the existing Git repository, with build root `frontend`, connected to `main`. Create a **separate** production Worker named `hookstride`, not `hookstride-dev`.

Set the **Cloudflare production Git build environment variable** `HOOKSTRIDE_CF_WORKER_NAME=hookstride` (not a backend/Coolify environment variable). The configuration defaults to `hookstride-dev` otherwise, so production must set this explicitly. The source-controlled config then binds all three API origins to `https://api.hookstride.voteeasy.net`.

Production build command: **leave empty**. The Vinext deploy command builds the application automatically; adding a separate build command duplicates the build.

Production deploy command (the existing `main` command):
```bash
pnpm deploy:vinext
```
The dev Worker stays separate and uses its existing `hookstride-dev` deployment configuration.

**Required Cloudflare Worker secrets (do not commit):**

```dotenv
HOOKSTRIDE_SESSION_SECRET=<new random 32+-character secret>
GOOGLE_OAUTH_CLIENT_ID=<existing Google OAuth client ID or dedicated production frontend client>
GOOGLE_OAUTH_CLIENT_SECRET=<corresponding Google OAuth client secret>
```

**Expected Cloudflare Worker bindings / values:**

```dotenv
HOOKSTRIDE_BACKEND_ORIGIN=https://api.hookstride.voteeasy.net
HOOKSTRIDE_PUBLIC_API_ORIGIN=https://api.hookstride.voteeasy.net
NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN=https://api.hookstride.voteeasy.net
```

These three are already provided by `frontend/cloudflare.config.ts` when `hookstride` is selected; don't override them with dev URLs. The Google OAuth callback is `https://hookstride.voteeasy.net/api/auth/google/callback`; register this URI in Google Cloud for the selected client. The Next.js implementation derives this callback from the production request URL when no `HOOKSTRIDE_GOOGLE_REDIRECT_URI` override is present. If explicitly configured, the value must be the exact URI above.

Optional Cloudflare public information: `HOOKSTRIDE_LEGAL_NAME`, `HOOKSTRIDE_LEGAL_POSTAL_ADDRESS`, `HOOKSTRIDE_LEGAL_NOTICE_EMAIL`, `HOOKSTRIDE_LEGAL_REGISTRATION_NUMBER`, `HOOKSTRIDE_DPC_REGISTRATION_NUMBER`, `NEXT_PUBLIC_HOOKSTRIDE_SUPPORT_EMAIL`. Do **not** set `NEXT_PUBLIC_LEGACY_DASHBOARD_URL` in production once Next.js replaces the templates.

## Release order

1. Add `api.hookstride.voteeasy.net` to **the existing** Coolify API resource, include it in `DJANGO_ALLOWED_HOSTS`, and verify HTTPS `/health/`, `/ready/`, `/control/v1/` and webhook endpoints.
2. Prepare the production Cloudflare Worker, secrets and Google callback on its Workers preview URL. Verify the frontend-to-production-API connection using safe test operations. Avoid payment or event mutations on production until intended.
3. Merge the code only when the production frontend is ready to take the website domain. A merge to `main` can trigger **Coolify auto-deploy**, which removes Django's public template routes. Coordinate Cloudflare custom-domain attachment so the old website is not left pointing to an API-only root.
4. Point `hookstride.voteeasy.net` to the production Cloudflare Worker and test login/Google/MFA, dashboard, destination/ingress, event delivery, replay, project-specific billing, legal pages and responsive layout.
5. After success, remove obsolete Django template source and template-only tests in a follow-up cleanup. Do not delete databases, Redis volumes, worker jobs or user records.

`backend-dev` and `frontend-dev` are already ancestors of `main` at the time this migration branch was prepared; this is a deployment/routing cleanup, not a new database or a wholesale dev Compose replacement.
