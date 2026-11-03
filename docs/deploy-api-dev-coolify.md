# Hookstride backend beta — Coolify, private Docker PostgreSQL + Redis

This is a **separate development backend** for the Cloudflare Vinext frontend.
It does not replace the existing production Django application, database, or
worker. Production `main` remains untouched.

## Deployment wiring

| Component | Configuration |
| --- | --- |
| Git repository | `quarj0/webhook-reliability-api` |
| Git branch | **`backend-dev`** (NOT `main` or frontend `dev`) |
| Coolify resource | **New** Git-based Docker Compose app, independent of production |
| Compose file | `/docker-compose.api-dev.yml` |
| Base directory | `/` |
| Public service | `api` on internal port `8000` only |
| Example API hostname | `https://api-dev.hookstride.voteeasy.net` (or your chosen beta API hostname) |
| Data services | Private `postgres:17-alpine` and `redis:7-alpine` containers |
| Durable storage | Two new Compose-owned volumes: `api_dev_postgres_data` and `api_dev_redis_data` |
| Background jobs | Celery `worker`, Celery `beat`, and one-shot `migrate` |

Create the **new** Coolify app before deploying. Do not edit the existing
production Coolify resource, reuse production storage, point the dev API at
Neon production, or change production DNS.

## Coolify environment variables

Enter these **three required secrets/settings** in this new Coolify app only:

| Name | Value |
| --- | --- |
| `DJANGO_SECRET_KEY` | A new random secret of at least 50 characters (different from production) |
| `DJANGO_ALLOWED_HOSTS` | Your beta API hostname **without** `https://` or a port |
| `POSTGRES_PASSWORD` | A newly generated PostgreSQL password of at least 16 characters (different from production) |

Generate secrets locally with Python and paste them directly into Coolify
as secret variables. Do not include the secrets in Git, URLs, or screenshots.

```bash
python -c 'import secrets; print(secrets.token_urlsafe(64))' # Django secret
python -c 'import secrets; print(secrets.token_urlsafe(32))' # PostgreSQL password
```

**Do not set `DATABASE_URL`** in this resource. `backend-dev` intentionally
rejects an external `DATABASE_URL` while `HOOKSTRIDE_API_DEV=1`.
The Compose file supplies `POSTGRES_HOST=postgres` and connects to its own
private PostgreSQL container without exposing database ports.

`DJANGO_DEBUG=0`, `HOOKSTRIDE_API_DEV=1`, Redis connection addresses and
internal database account/name are supplied by Compose, not Coolify.

Optional environment variables for full integration:

- `HOOKSTRIDE_FRONTEND_ORIGIN`: `https://hookstride-dev.quarjoba.workers.dev`
  (preconfigured as the development default in Compose). Needed for Paystack checkout callbacks.
- `RESEND_API_KEY` and `AUTH_EMAIL_FROM`: **test** Resend credentials and
  verified sender address for email one-time codes.
- `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`: same
  beta-approved Google OAuth client used by the Cloudflare frontend.
- `PAYSTACK_SECRET_KEY`: **test/sandbox** key only, never a live key.
- `HOOKSTRIDE_SUPPORT_EMAIL`: monitored beta support mailbox if desired.

Webhook ingress and RapidAPI are disabled; enable neither for initial beta
testing. Production-style HTTPS redirects and secure cookies remain enabled.

## Enable incoming provider connections in development

The beta Compose stack defaults inbound ingress to **off**. This is why the
Connections dashboard reports that incoming integrations are unavailable:
Django intentionally returns 404 for disabled ingress endpoints.

To enable provider webhook receivers, first provision a **dedicated egress
proxy** that blocks loopback, private-network, link-local and cloud-metadata
destinations. The proxy must be reachable from the `api` and `worker`
containers. Keep credentials isolated from production.

Then configure these on the **backend-dev Coolify application only**:

```dotenv
WEBHOOK_INGRESS_ENABLED=1
WEBHOOK_INGRESS_ENCRYPTION_KEY=<URL-safe base64 encoding of exactly 32 random bytes>
WEBHOOK_EGRESS_PROXY=<URL of the configured, SSRF-restricting egress proxy>
```

Generate a distinct encryption key privately with:

```bash
python3 -c 'import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())'
```

**Never reuse a production encryption key, and never rotate this key without a
plan to re-encrypt existing source secrets.** Do not set
`WEBHOOK_INGRESS_ENABLED=1` until the other two values are configured:
production-mode Django refuses to start without them. The defaults remain
securely disabled until the environment is ready. Redeploy the dev Compose
application after changing its environment. The frontend will then load the
incoming source/route/binding APIs.

## API-only routes

With `HOOKSTRIDE_API_DEV=1`, Django selects `config.api_urls` instead
of rendering the old Django marketing/dashboard/templates. This backend offers:

- `GET /health/`: process health
- `GET /ready/`: PostgreSQL and Redis readiness
- `GET /status/`: database, Redis, and Celery pipeline status
- `/control/v1/...`: account login, MFA, projects, keys, billing, team, etc.
- `/api/v1/...`: webhook delivery API
- `/ingest/v1/...`: ingress URLs (feature remains disabled)
- `/billing/webhooks/paystack/`: signed Paystack webhook receiver
- `/rapidapi/v1/...`: endpoints disabled by default

`/`, `/app/`, `/docs/`, `/admin/` are **not** served by the dev API.
Their user-facing equivalents belong to the deployed Cloudflare frontend.
All API authentication remains enforced by Django.

## Wire Cloudflare dev frontend to this backend

In the **separate** `hookstride-dev` Cloudflare Worker settings, set
the runtime variables:

```text
HOOKSTRIDE_BACKEND_ORIGIN=https://api-dev.hookstride.voteeasy.net
HOOKSTRIDE_PUBLIC_API_ORIGIN=https://api-dev.hookstride.voteeasy.net
NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN=https://api-dev.hookstride.voteeasy.net
```

The approved beta frontend origin is **`https://hookstride-dev.quarjoba.workers.dev`**. This is **not** a Django `ALLOWED_HOSTS` entry: that setting must contain the backend API hostname (for example, `api-dev.hookstride.voteeasy.net`). The beta frontend communicates with Django through its server-side Next.js API handlers, so ordinary dashboard requests do not require browser CORS allowances.

Replace the example with the actual hostname you add in Coolify.
Do not point these variables at production for beta tests.

Also configure a distinct `HOOKSTRIDE_SESSION_SECRET` in the Cloudflare
Worker secrets. Register the exact beta frontend OAuth callback URI:
`https://YOUR-BETA-FRONTEND/api/auth/google/callback`.
The frontend calls Django server-to-server via its `/api/...` routes, so
browser CORS access to Django is not required for normal dashboard operation.

Use different email, webhook destinations, payment credentials and users
for the beta environment. Your test events can still send real HTTP requests
to destination URLs, so use receivers you own.

## Verify after deployment

```bash
API_DEV_ORIGIN=https://api-dev.hookstride.voteeasy.net
curl -fsS "$API_DEV_ORIGIN/health/"
curl -fsS "$API_DEV_ORIGIN/ready/"
curl -fsS "$API_DEV_ORIGIN/status/"
curl -I "$API_DEV_ORIGIN/"
curl -I "$API_DEV_ORIGIN/docs/"
```

Expect `health` and `ready` to return 200; `status` returns 200 after
Beat/worker heartbeat is established (otherwise 503). Both the homepage
and Django docs should be 404 in API-only mode.

From the frontend, test email code, MFA, project creation, API keys, webhook
destinations, event delivery/replay, and a Paystack **test-mode** checkout.
Read the logs of the **backend-dev** `api`, `worker`, `beat`,
`postgres`, and `redis` services if a step fails.

Important: the repository's existing `.github/workflows/coolify.yml`
deploys **`main` only** and deliberately does not deploy `backend-dev`.
Configure Git auto-deploy for the new Coolify app's `backend-dev` branch,
or manually deploy within that app. The deployment can be tested without
any modification to the production Coolify resource.
