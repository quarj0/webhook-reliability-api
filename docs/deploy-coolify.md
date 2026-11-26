# Hookstride API — Contabo + Coolify deployment

This document covers the API, delivery worker, Celery Beat scheduler, one-shot
database migration and durable internal Redis using a **single Git-based
Docker Compose application** in Coolify, with external **Neon PostgreSQL**.

## Before deployment

Use a separate Neon database/project for this service. Choose the Neon
region nearest to the Contabo host, and use its **pooled** connection hostname.
The repository ships with Python 3.14.6, Django 6.1 and a Dockerfile.

The production frontend is served by the Cloudflare Worker at
`https://hookstride.com`. This Compose stack serves the Django API at
`https://api.hookstride.com`; keep the two hostnames assigned to their
respective services.

No production Stripe/Paystack secrets are required: this is a provider-neutral
**outbound webhook delivery** service, not a payment gateway.

## Production hostname cutover

1. Leave the apex `hookstride.com` assigned to the Cloudflare
   frontend Worker. In Cloudflare DNS, configure an `api` A record pointing
   `api.hookstride.com` to the confirmed Contabo server IP.
2. In the **existing** Coolify application, replace any apex-domain
   association with `https://api.hookstride.com` on the `api`
   service's internal port `8000`. Configure TLS/Let's Encrypt and verify
   the certificate.
3. Set Coolify `DJANGO_ALLOWED_HOSTS=api.hookstride.com` (no scheme).
   Keep the existing `DATABASE_URL` and `DJANGO_SECRET_KEY`, and do not
   create another application or database to change the hostname.
4. In the Google OAuth client's **Authorized redirect URIs**, register the
   frontend callback:
   `https://hookstride.com/api/auth/google/callback`.
   The frontend exchanges the authorization code and sends the verified-login
   token to the API; do not use the API hostname as this callback.
   Configure Paystack's webhook as
   `https://api.hookstride.com/billing/webhooks/paystack/`.
5. Redeploy only after DNS and TLS are ready, then run the smoke check.
   Do not send production sign-in or billing traffic over HTTP.

## 1. Create the Git-based application in Coolify

1. Open the Contabo server in Coolify and select a project/environment.
2. Add application from private GitHub repository
   `quarj0/webhook-reliability-api`.
3. Select **Docker Compose** build pack and the `main` branch.
4. Set Docker Compose location to `/docker-compose.coolify.yml`, base directory
   `/`, and managed Compose deployment (not Raw). This is the canonical
   production Compose file. For an existing Coolify resource previously
   configured with the legacy production file, update the path in that same
   resource before redeploying. Preserve its existing Neon database and
   persistent Redis volume.
5. In the Domains setting select **api** service, internal port **8000**.
   Set `https://api.hookstride.com:8000` if Coolify requires the
   internal port in its domain field. The `:8000` part selects the internal
   service port; public visitors use `https://api.hookstride.com`
   without a port.
6. Route only `api` publicly. Do **not** publish `worker`, `beat`, `redis`
   or `migrate`, and do not open host ports for them.

Coolify recognizes `${VARIABLE}` placeholders and displays them under
Environment Variables. Required placeholders use `${VARIABLE:?}`.

## 2. Enter Coolify environment variables

**Required — enter actual values privately in Coolify:**

| Variable               | Meaning                                                                        |
| ---------------------- | ------------------------------------------------------------------------------ |
| `DATABASE_URL`         | Your existing Neon PostgreSQL URL, including credentials and TLS query options |
| `DJANGO_ALLOWED_HOSTS` | `api.hookstride.com` (hostname only; no scheme or port)                        |
| `DJANGO_SECRET_KEY`    | Your existing Django secret, at least 50 characters                            |
| `WEBHOOK_SIGNING_KEYS` | Private JSON keyring of base64-encoded 32-byte wrapping keys                   |

The original three variables remain required Compose placeholders. Encrypted
destination writes additionally require the private signing keyring at runtime.
Provision it for API, worker and beat **before deploying** this revision. Follow
[the fleet upgrade and backfill sequence](SIGNING_KEY_OPERATIONS.md), including
the explicit temporary legacy-write phase if old readers will coexist.
Keep the existing Neon connection string and Django secret unchanged.
`DATABASE_URL` must use `postgres://` or `postgresql://` and must
include a username, password, hostname and database name. Typical Neon
strings include `?sslmode=require&channel_binding=require`.
Do not paste this connection string into logs, a Git commit, or chat.

Generate the application secret **locally**, not in chat or Git:

```bash
python -c 'import secrets;print(secrets.token_urlsafe(64))'
```

All non-secret settings have defaults in `config/settings.py` or
fixed values in `docker-compose.coolify.yml`. You do **not** need to add
Postgres host/user/password fields, Redis URLs, worker concurrency, HSTS
flags, or service feature flags to Coolify's environment form.

Compose selects production mode (`DJANGO_DEBUG=0`) and supplies the internal
service environment. Django's `config/settings.py` owns HTTPS redirect,
secure cookies, proxy-header trust, and HSTS defaults. Internal Redis
connection addresses are provided automatically. Optional inbound ingress
remains disabled until separately configured. The database always uses
`DATABASE_URL` and fails closed rather than falling back to SQLite. To enable inbound later, plan a
separate security-reviewed deployment with its own encryption key and
network-restricted egress proxy.

Redis has a private Docker network connection and persistent `redis_data`
volume; the stack uses separate logical Redis DBs for broker, result backend
and cache. No Redis credentials/hostname are exposed publicly.

**Settings safety:**

- Compose forces `DJANGO_DEBUG=0`; Django settings enable secure cookies
  and HTTPS redirects in production.
- Coolify's trusted reverse proxy must set `X-Forwarded-Proto` correctly;
  Django enables proxy-header trust by default in production. Deployments
  without a trusted proxy must explicitly disable this setting.
- HSTS is initially only one hour and does not include subdomains/preload.
  Increase HSTS only when the final domain has been verified.
- Neon URL and Django secret remain in Coolify; never commit them.
- For production security, restrict outbound egress with a firewall/egress
  proxy (especially link-local/metadata and private network ranges). The
  application's DNS/URL checks **do not eliminate DNS-rebinding SSRF**.
- Set backups and monitoring for Neon and the persistent Redis volume.
  Webhook event state lives in PostgreSQL; Redis availability is still
  required for timely job publication and delivery.

## 3. Deploy and verify

1. Save all required environment variables, then Deploy.
2. Check deployment logs: `redis` healthy; `migrate` completes successfully;
   `api`, `worker`, `beat` running. The worker should use the
   `gevent` pool and 100 greenlets by default.
3. Check HTTPS and the reverse proxy on `https://api.hookstride.com`.

From a terminal, using your actual deployed HTTPS URL:

```bash
export WEBHOOK_API_BASE_URL="https://api.hookstride.com"
bash scripts/smoke-deployment.sh
```

The smoke test checks `/health/`, `/ready/`, `/docs/`, and `/status/`.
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
export WEBHOOK_API_BASE_URL="https://api.hookstride.com"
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
- Terminal delivery logs expire 7 days from completion on Free, 30 on Flex,
  and 90 on Team by default. Use `python manage.py prune_webhook_data --dry-run`
  to preview a rollout. Cleanup processes bounded batches, preserves pending and
  in-flight deliveries, and retains compact outbound acceptance receipts for a
  further 365 days by default.
- Keep a single authoritative deployment and separate secrets for staging.
- Watch queue depth, stale `delivering` events, failed delivery counts and
  Neon DB utilization. `/status/` is a health signal, not a proof of actual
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
DATABASE_URL=postgresql://user:dummy@example.invalid/test?sslmode=require \
  docker compose -f docker-compose.coolify.yml config --quiet

docker build -t webhook-reliability-api:release .
```

These checks do not create production resources. Test deliveries against
real sandbox receivers before enabling customer traffic.

## Restrict inbound requests to staging pilot projects

Set `WEBHOOK_INGRESS_PROJECT_IDS` on the Django staging application to the
comma-separated project UUIDs that may receive signed inbound requests. The
existing `WEBHOOK_INGRESS_ENABLED` switch and credential encryption and egress
settings still apply. An empty project list admits no incoming requests.
Unsetting the variable or using `*` preserves the existing unrestricted
behavior when the gateway is enabled. Project management APIs remain available
for preparing sources before adding a project to the list.
