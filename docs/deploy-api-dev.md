# Hookstride API beta — Coolify deployment

Deploy this **API-only** backend from GitHub branch `backend-dev` as a **new, separate Coolify Docker Compose application**. Do not change the existing production Hookstride application or reuse its database, secrets, Redis volume, or hostname.

## Coolify source settings

| Setting                          | Value                                                                |
| -------------------------------- | -------------------------------------------------------------------- |
| Git repository                   | `quarj0/webhook-reliability-api`                                     |
| Branch                           | `backend-dev`                                                        |
| Build pack                       | Docker Compose (managed, not Raw)                                    |
| Base directory                   | `/`                                                                  |
| Compose file                     | `/docker-compose.api-dev.yml`                                        |
| Domain                           | `https://api-dev.hookstride.com` (or your chosen API-only beta host) |
| Domain service and internal port | `api`, port `8000`                                                   |

This document uses `api-dev.hookstride.com` as an **example custom hostname**; replace it with a beta subdomain you own. Create a Cloudflare DNS A record pointing to `167.86.121.75` (prefer DNS-only during certificate issuance). Coolify must serve the API over HTTPS with a valid certificate before connecting the Cloudflare Worker. Check that the hostname is not assigned to another Coolify resource.

**Do not use `https://api-dev.hookstride.com`** for beta integration. Coolify documents its generated `sslip.io` hostnames as HTTP-only tests and cautions that Let's Encrypt rate-limits the shared `sslip.io` zone. The SSL hostname mismatch observed there will not be fixed by changing Django settings. You may retain `http://api-dev.hookstride.com` only for temporary internal HTTP checks, not Cloudflare production-mode API calls. Attach the hostname **only** to the API service. Postgres, Redis, migrate, worker and beat stay private.

## Required Coolify environment variables

- `DJANGO_ALLOWED_HOSTS=api-dev.hookstride.com` (host only, no scheme)
- `DJANGO_SECRET_KEY`: a **new beta-only** random secret of at least 50 characters
- `POSTGRES_PASSWORD`: a **new beta-only** random password of at least 16 characters

Generate both secrets locally:

```bash
python3 - <<'PY'
import secrets
print("DJANGO_SECRET_KEY=", secrets.token_urlsafe(64))
print("POSTGRES_PASSWORD=", secrets.token_urlsafe(48))
PY
```

Copy the values privately into **only the beta** Coolify application's environment. Do not paste them into chat or commit them.

**Do not set `DATABASE_URL`** in the beta app; `HOOKSTRIDE_API_DEV=1` requires a private Compose PostgreSQL service and actively rejects any external database URL. The Compose file supplies `POSTGRES_HOST=postgres`, `POSTGRES_USER=hookstride_dev`, `POSTGRES_DB=hookstride_dev`, `HOOKSTRIDE_API_DEV=1`, `DJANGO_DEBUG=0`, and the internal Redis addresses automatically.

The beta frontend is **`https://hookstride-dev.quarjoba.workers.dev`**. The Compose stack defaults `HOOKSTRIDE_FRONTEND_ORIGIN` to this exact HTTPS origin, which is used for Paystack checkout callbacks. You can set it explicitly in Coolify if preferred. **Do not include this frontend host in `DJANGO_ALLOWED_HOSTS`**: that setting must contain only the backend API's hostname. Next.js calls the Django API server-side, so CORS is not needed for that connection.

Optional for integrations (use **test credentials**): `RESEND_API_KEY`, `AUTH_EMAIL_FROM`, `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `PAYSTACK_SECRET_KEY`, `HOOKSTRIDE_FRONTEND_ORIGIN` (the Cloudflare beta frontend origin without a trailing slash). Inbound ingestion and RapidAPI are disabled by default.

## Stack services

| Service    | Function                                                     | Public?    |
| ---------- | ------------------------------------------------------------ | ---------- |
| `postgres` | PostgreSQL 17 with `api_dev_postgres_data` persistent volume | No         |
| `redis`    | Redis 7 with `api_dev_redis_data` persistent volume          | No         |
| `migrate`  | One-shot schema migrations                                   | No         |
| `api`      | Django/Gunicorn JSON control and event API                   | Yes, HTTPS |
| `worker`   | Celery delivery jobs                                         | No         |
| `beat`     | Celery reconciliation schedules                              | No         |

The Django template frontend, public pages, Django docs, and Django admin URLs are intentionally unavailable in API-dev mode. Next.js/Vinext on Cloudflare owns the public website. The API retains `/control/v1/`, `/api/v1/`, `/ingest/v1/`, `/billing/webhooks/paystack/`, `/health/`, `/ready/`, and `/status/`.

## Connect the existing Cloudflare `dev` frontend

Set these in the separate Cloudflare Worker `hookstride-dev` environment:

```env
HOOKSTRIDE_BACKEND_ORIGIN=https://api-dev.hookstride.com
HOOKSTRIDE_PUBLIC_API_ORIGIN=https://api-dev.hookstride.com
NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN=https://api-dev.hookstride.com
```

Also configure `HOOKSTRIDE_SESSION_SECRET` as a long, independent Worker secret. Google OAuth must use a redirect URI on the Cloudflare frontend (`https://hookstride-dev.quarjoba.workers.dev/api/auth/google/callback`) registered in Google Cloud, with matching app credentials.

**Do not point the beta Worker at the production API.** Otherwise testing can modify production users, projects, billing, and events.

## Deployment checks

After the Compose application starts, `postgres` and `redis` should be healthy, `migrate` should exit successfully, then `api`, `worker`, and `beat` should be running.

```bash
API=https://api-dev.hookstride.com
curl -fsS "$API/health/"
curl -fsS "$API/ready/"
curl -fsS "$API/status/"
curl -i "$API/"     # should be 404: API-only
curl -i "$API/docs/" # should be 404: docs live on Cloudflare
```

`/ready/` checks database + Redis; `/status/` checks their health plus Celery heartbeat. Allow for initial worker startup when checking `/status/`. Test login, Google OAuth/MFA, project-scoped API keys, events/replays, and **Paystack test-mode** billing through the Cloudflare beta frontend.

## Local configuration validation (no live credentials)

```bash
DJANGO_SECRET_KEY=dev-only-validation-secret-with-more-than-fifty-characters-1234567890 \
DJANGO_ALLOWED_HOSTS=api-dev.example.com \
POSTGRES_PASSWORD=local-only-example-password-not-for-deployment \
docker compose -f docker-compose.api-dev.yml config --quiet

uv sync --frozen --all-groups
uv run python manage.py check
uv run pytest -q tests/test_backend_dev_deployment.py
```

Using real persistent volumes means a Coolify redeploy retains test data. Deleting the beta app and removing its volumes is a separate, destructive operation; export what you need first.
