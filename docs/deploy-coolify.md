# Webhook Reliability API — Contabo + Coolify deployment

This document covers the API, delivery worker, Celery Beat scheduler, one-shot
database migration and durable internal Redis using a **single Git-based
Docker Compose application** in Coolify, with managed **Supabase PostgreSQL**.

## Before deployment

Use a dedicated **Supabase project** for this service, preferably in a region
close to the Contabo VPS. Don't mix it with the data of other applications.
The Django backend connects using PostgreSQL credentials, not Supabase API
keys. On an IPv4 VPS, use the **Supavisor Session pooler (port 5432)**.
The repository ships with Python 3.14.6, Django 6.1 and a Dockerfile.

The application has no frontend build. Domain selection is separate;
do not reuse a URL owned by another application.

For the **first staging deployment**, use Coolify's generated application
domain. If the server has a **wildcard domain with valid DNS**, Coolify can
generate an HTTPS hostname on that domain. Otherwise, its fallback generated
`sslip.io` domain is **HTTP only**; it is useful for *unauthenticated
health/smoke tests*, not sending credentials or real provider webhooks.
Do not change a generated `http://...sslip.io` URL to `https://`;
Let's Encrypt issuance for the shared domain is rate-limited. Configure a
trusted HTTPS hostname before testing authenticated or provider integrations.

No Stripe/Paystack credentials are needed to bring up the service itself.
For inbound provider connectors, register source-specific signing secrets
only after HTTPS and credential protection have been configured.

## 1. Create the Git-based application in Coolify

1. Open the Contabo server in Coolify and select a project/environment.
2. Add application from private GitHub repository
   `quarj0/webhook-reliability-api`.
3. Select the **Docker Compose** build pack and
   `feat/universal-inbound-routing` for staging (it includes both pending
   PR #6 and PR #7). Merge the changes only after validation and review.
4. Set Docker Compose location to `/docker-compose.coolify.yml`, base directory
   to `/`, and normal/managed Compose deployment (NOT Raw).
5. In the Domains setting select the **api** service, internal port
   **8000**. Choose **Generate domain** (or use the Coolify-assigned domain
   for that service); keep the exact HTTP/HTTPS scheme assigned by Coolify.
   The configuration can contain `:8000` as the **internal** target port,
   not a browser-facing port. Do not assign domains to other services.
6. Route only `api` publicly. Do **not** publish `worker`, `beat`, `redis`
   or `migrate`, and do not open host ports for them.

Coolify recognizes `${VARIABLE}` placeholders and displays them under
Environment Variables. Required placeholders use `${VARIABLE:?}`.

## 2. Enter Coolify environment variables

**Required — enter actual values privately in Coolify:**

| Variable | Meaning |
| --- | --- |
| `DJANGO_SECRET_KEY` | Unique, random secret of at least 50 characters |
| `DJANGO_ALLOWED_HOSTS` | Exact Coolify hostname, without the scheme/port |
| `DATABASE_URL` | Full Supabase **Session pooler** PostgreSQL connection URI |

**Use the Supabase database connection screen, NOT Settings → Integrations →
GitHub.** This Django service manages its own schema with Django migrations.

In **Supabase Dashboard → Connect → Session pooler**, copy the **complete
connection string** and paste it into the **single** Coolify environment
variable `DATABASE_URL`. Replace the placeholder password with the actual
database password. Use the **Session pooler on port 5432** for the IPv4
Contabo VPS.

```env
# Example format only; copy the exact URI from Supabase Connect.
DATABASE_URL=postgresql://postgres.PROJECT_REF:ENCODED_PASSWORD@POOLER_HOST:5432/postgres?sslmode=require
```

A few safeguards:

- Supabase passwords containing reserved URL characters (e.g. `@`, `#`,
  `?`, `/`) must use **percent-encoding** in the URI. The Supabase Connect
  panel provides the URI template; if necessary encode the password yourself.
- **Never commit the live URL** or paste it into chat, screenshots or logs.
  Enter it in Coolify's encrypted/sensitive Environment Variables UI.
- `DATABASE_URL` takes precedence over the legacy `POSTGRES_*` settings.
  **No separate host, user, password or port variables are required** when
  the URL is supplied.
- The Django configuration accepts `postgres://` and `postgresql://`,
  requires a hostname, database name, username and password, and enforces
  TLS in production. If `sslmode` is absent, it defaults to `require`.
- If you previously populated split `POSTGRES_*` variables, they remain
  supported as a fallback when `DATABASE_URL` is blank.
- Use a **dedicated Supabase project for staging**. Do not run staging
  migrations against another application's live production database.
- Django retains `POSTGRES_CONN_MAX_AGE=60` for the API service and `0`
  for worker/migration processes to avoid too many persistent pooled sessions.

**Why Session pooler:** it accepts IPv4 connections and supports long-running
application processes. Transaction pooler on port 6543 is better suited to
short-lived serverless clients and can conflict with session-scoped features.

**Redis remains inside the existing Docker Compose stack**, with private
service hostname `redis`, append-only persistence at `redis_data`, and no
published host port. No external Redis service or Supabase Redis integration
is required.

Generate the application secret **locally**, not in chat or Git:

```bash
python -c 'import secrets;print(secrets.token_urlsafe(64))'
```

Optional variables are already defaulted in the Compose file:

```env
# URL mode does not require any POSTGRES_* variables.
WEBHOOK_API_RATE=600/min
WEBHOOK_MAX_ATTEMPTS=6
WEBHOOK_MAX_FANOUT=25
WEBHOOK_INGEST_RATE=1000/min
WEBHOOK_REQUEST_TIMEOUT_SECONDS=10
WEBHOOK_DELIVERY_LEASE_SECONDS=60
WEBHOOK_EVENT_RETENTION_DAYS=30
WEBHOOK_RECONCILE_INTERVAL_SECONDS=60
WEBHOOK_RECONCILE_BATCH_SIZE=500
CELERY_WORKER_CONCURRENCY=100
RAPIDAPI_ENABLED=0
```

Redis has a private Docker network connection and persistent `redis_data`
volume; the stack uses separate logical Redis DBs for broker, result backend
and cache. No Redis credentials/hostname are exposed publicly.

Only enable RapidAPI after registering a proxy and adding a secret
(`RAPIDAPI_ENABLED=1`, `RAPIDAPI_PROXY_SECRET` at least 32 characters).
The initial deployment should use direct control-plane API keys.

**Generated sslip.io HTTP-only staging mode:**

If Coolify assigned an **HTTP** `sslip.io` domain, set these extra
environment variables **explicitly** in Coolify:

```env
DJANGO_SECURE_SSL_REDIRECT=0
DJANGO_SECURE_HSTS_SECONDS=0
```

The production Compose default remains `DJANGO_SECURE_SSL_REDIRECT=1`.
For a trusted HTTPS wildcard/custom domain, retain that default and HSTS.
Always set `DJANGO_ALLOWED_HOSTS` to the generated hostname **without**
`http://`, `https://`, or any port.

**Do not send API keys, session tokens, source signing secrets, Paystack
events or real third-party traffic through the HTTP staging domain.** Only
run the unauthenticated health smoke check until HTTPS is in place.

**Settings safety:**

- The stack forces `DJANGO_DEBUG=0` and secure cookies, with HTTPS
  redirect enabled by default.
- Coolify's reverse proxy must set `X-Forwarded-Proto` correctly, because
  `DJANGO_TRUST_PROXY_SSL_HEADER=1` is set.
- HSTS is initially only one hour and does not include subdomains/preload.
  Increase HSTS only when the final domain has been verified.
- Supabase credentials remain in Coolify; never commit `.env.production`.
- For production security, restrict outbound egress with a firewall/egress
  proxy (especially link-local/metadata and private network ranges). The
  application's DNS/URL checks **do not eliminate DNS-rebinding SSRF**.
- Set backups and monitoring for Supabase and the persistent Redis volume.
  Webhook event state lives in PostgreSQL; Redis availability is still
  required for timely job publication and delivery.

## 3. Deploy and verify

1. Save all required environment variables, then Deploy.
2. Check deployment logs: `redis` healthy; `migrate` completes successfully;
   `api`, `worker`, `beat` running. The worker should use the
   `gevent` pool and 100 greenlets by default.
3. Check HTTPS and the reverse proxy on your selected domain.

From a terminal, using your actual deployed HTTPS URL:

```bash
# HTTPS wildcard or custom domain — recommended
export WEBHOOK_API_BASE_URL="https://your-webhooks-domain.example"
bash scripts/smoke-deployment.sh

# HTTP-only sslip.io generated domain — health checks ONLY
export WEBHOOK_API_BASE_URL="http://<actual-generated-host>.sslip.io"
unset WEBHOOK_API_KEY
WEBHOOK_ALLOW_INSECURE_SMOKE=1 bash scripts/smoke-deployment.sh
```

The smoke test checks `/health/`, `/ready/`, `/schema/`, and `/status/`.
The operational heartbeat needs a scheduled task and worker execution; on a
fresh deployment, allow a short initial startup window before assessing it.
**A healthy `/ready/` does not prove the worker is delivering events.**
Use `/status/` to detect a stale Beat-to-worker pipeline.

(Optional) Export a project API key in the same private shell to test
authenticated direct control-plane access without printing the key:

```bash
export WEBHOOK_API_KEY="<your-generated-project-key>"
bash scripts/smoke-deployment.sh
```

## 4. Create a project and perform an actual delivery

Open Coolify's API container terminal or run a one-shot command with its same
runtime environment after migration:

```bash
python manage.py bootstrap_project
```

The command prints a `whrk_...` API key **once**. Store it in a secret store.
It is hashed in the database and cannot be retrieved again from Django.

Create an endpoint pointing to a receiver **you control** (for instance a
test service that returns HTTP 200 and records the raw request):

```bash
export WEBHOOK_API_BASE_URL="https://your-webhooks-domain.example"
export WEBHOOK_API_KEY="<project-key>"
export WEBHOOK_TEST_RECEIVER_URL="https://your-test-receiver.example/webhook"

curl --fail-with-body -sS -X POST \
  "${WEBHOOK_API_BASE_URL}/api/v1/endpoints/" \
  -H "Authorization: Bearer ${WEBHOOK_API_KEY}" \
  -H "Content-Type: application/json" \
  -d "{\"name\":\"Sandbox receiver\",\"url\":\"${WEBHOOK_TEST_RECEIVER_URL}\"}"
```

Copy the endpoint UUID privately, and send a test event:

```bash
curl --fail-with-body -sS -X POST \
  "${WEBHOOK_API_BASE_URL}/api/v1/events/" \
  -H "Authorization: Bearer ${WEBHOOK_API_KEY}" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: production-smoke-001" \
  -d '{"endpoint":"REPLACE_ENDPOINT_UUID","event_type":"smoke.deliver","payload":{"ok":true}}'
```

Use `GET /api/v1/events/<event-uuid>/` and confirm status
`delivered`, at least one HTTP 2xx delivery attempt, the receiver's
signature header, and a single ingestion on duplicate idempotency requests.
For retry testing, have your test receiver respond 500 once, then 200,
and verify the attempt history/backoff. Test terminal replay separately.

## 5. Routine maintenance

- `/health/`: API process liveness only.
- `/ready/`: DB and cache reachable.
- `/status/`: DB/cache plus fresh worker heartbeat (scheduled every 60s,
  TTL 180s; HTTP 503 if degraded).
- Celery Beat schedules delivery reconciliation every 60s by default and
  terminal-event retention cleanup every 24h. **Do not run multiple Beat
  instances** for the same deployment.
- Scheduled pruning only deletes old **delivered/failed** events, never pending
  or in-flight events. Tune `WEBHOOK_EVENT_RETENTION_DAYS` if required.
- Keep a single authoritative deployment and separate Supabase databases
  and secrets for staging versus production.
- Watch queue depth, stale `delivering` events, failed delivery counts and
  Supabase DB utilization. `/status/` is a health signal, not a proof of actual
  delivery success.

## 6. Local release gate

Run local test checks with a disposable SQLite test database (the script
explicitly disables any production PostgreSQL environment values):

```bash
bash scripts/validate-local.sh
```

Validate Compose with **dummy values** and build the production Docker image
(where Docker is installed):

```bash
DJANGO_SECRET_KEY=dummy-long-secret-string-only-for-compose-validation-123456789 \
DJANGO_ALLOWED_HOSTS=test.example.com \
DATABASE_URL='postgresql://test:dummy@example.invalid:5432/test?sslmode=require' \
  docker compose -f docker-compose.coolify.yml config --quiet

docker build -t webhook-reliability-api:release .
```

These checks do not create production resources. Test deliveries against
real sandbox receivers before enabling customer traffic.
