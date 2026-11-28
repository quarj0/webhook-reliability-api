# Hookstride API

Reliable, project-isolated event delivery infrastructure for applications, services, and developer platforms.

The service accepts an event, persists it before delivery, meters usage, queues delivery through Celery, signs outbound requests, retries transient failures, records every attempt, self-recovers stale/due deliveries, and supports manual replay of terminal events.

## What is Hookstride, and why would you use it?

Hookstride is a developer-facing **webhook delivery service**. Your backend
creates a business event, such as `booking.confirmed`, and submits it to
`POST /api/v1/events/` with a project API key and destination UUID.
Hookstride stores the event, sends signed HTTP POST requests to the configured
receiver, retries supported transient failures, and records delivery attempts.

Building a webhook **receiver** is usually straightforward. Running a durable
delivery queue with backoff, signatures, idempotency, diagnostics, and replay
requires more infrastructure. Hookstride handles that delivery layer while
your applications remain responsible for business logic and safe, idempotent
receiver processing.

**Integration:** build or choose a receiving endpoint (not a website homepage),
register its URL and keep its signing secret, generate a project API key,
then send events from your backend. The standard outgoing API targets **one
destination per event**. The optional inbound gateway is disabled by default.

For a beginner-friendly explanation visit `/how-it-works/`. For code samples
and signature verification visit `/docs/#send-events` and
`/docs/#receive-webhooks`.

## Applications and event types

Hookstride is **general-purpose reliable event delivery**—not a payment webhook
product. Your application chooses the event types and sends them to a configured
destination. Examples:

| Application               | Event                    | Example receiver                     |
| ------------------------- | ------------------------ | ------------------------------------ |
| Messaging & notifications | `message.created`        | Notification-processing backend      |
| Booking & logistics       | `booking.confirmed`      | Scheduling or fulfillment service    |
| SaaS & collaboration      | `task.updated`           | Integration or audit service         |
| Commerce & fintech        | `order.paid`             | Order-processing backend             |
| Identity workflows        | `verification.completed` | Customer's identity approval handler |
| Devices & operations      | `device.alert`           | Incident or monitoring service       |

These are **examples**, not hard-coded event names or automatic provider
integrations. Hookstride does not create bookings, send messages or push
notifications, verify users, process payments, or execute your business logic.
The sending backend decides that an event is true; the receiver processes it.

**Webhooks vs WebSockets:** Hookstride delivers signed HTTP webhooks
asynchronously, with at-least-once semantics, retries, and an audit trail.
It **does not** provide WebSocket sessions, chat rooms, presence, live typing
indicators, or continuous streaming. Use an appropriate real-time transport
for interactive user-facing communications; use Hookstride to notify other
backends once the underlying event is committed. Near-real-time delivery is
possible, but latency and immediate arrival are not guaranteed.

The standard outgoing API sends to one destination. The additional
`POST /api/v1/events/fanout/` endpoint accepts several active destinations
in the same project, atomically creates a separate signed event for each and
charges one existing event unit per recipient. See
[`docs/OUTBOUND_FANOUT.md`](docs/OUTBOUND_FANOUT.md) for staging guidance.
Optional inbound routing has separate security controls and remains disabled
by default.

## Hookstride CLI

Use the optional terminal client to manage projects and destinations, inspect
incoming connections and delivery activity, send test events, and view
project-isolated billing history. The interactive console shares the same
command set. Project/destination writes require the appropriate role; sending
a test event requires a separate project delivery key.

```bash
uv tool install hookstride-cli
# Launch the interactive operator console
hookstride console
hookstride projects list
hookstride --json projects list
```

See [`cli/README.md`](cli/README.md) for command examples, one-time
signing-secret output, separate Control and delivery API keys, environment
selection, and limitations. Credential management, billing changes and
other sensitive account operations are not CLI commands.

## Current capabilities

- Multi-tenant `Account -> Project -> API key` isolation
- Project API keys stored only as SHA-256 digests
- API key revocation, expiry support, and last-used tracking
- Project-scoped endpoints, events, statistics, usage, and replay
- Workspace-wide event allowances: Free calendar-month units, Team prepaid 30-day periods, and Flex credits
- HMAC SHA-256 webhook signatures
- Durable event persistence before delivery
- Celery + Redis asynchronous delivery
- Database-backed delivery leases to prevent concurrent workers from normally delivering the same event
- Periodic delivery reconciliation for stale leases and due events
- Retry backoff with `Retry-After` support
- Idempotent event ingestion through `Idempotency-Key`
- Idempotency conflict detection
- Delivery-attempt audit trail
- Endpoint signing-secret rotation
- SSRF protection for webhook destinations
- Redirects disabled for outbound delivery
- Payload-size limits and bounded response-body capture
- Per-project API throttling
- Pagination and event filtering
- Custom, searchable API documentation with cURL, JavaScript, and Python examples
- Versioned endpoint reference and request/response examples
- Liveness and readiness endpoints
- Event-retention pruning command
- Production Gunicorn + WhiteNoise support
- Production Docker image
- Django admin for operational visibility

## Stack

- Python 3.14.6
- Django 6.1
- Django REST Framework 3.18
- PostgreSQL
- Redis
- Celery 5.6
- httpx
- drf-spectacular
- Gunicorn
- WhiteNoise
- uv

## Architecture

```text
Client application
      |
      | POST /api/v1/events/
      v
Django REST API
      |
      | persist + meter event
      v
PostgreSQL
      |
      | publish delivery task after commit
      v
Redis -> Celery worker
      |
      | claim DB delivery lease
      | signed HTTP POST
      v
Customer webhook endpoint
      |
      +--> 2xx  -> delivered
      |
      +--> transient failure -> retry
      |
      +--> permanent failure -> failed / replayable

Celery Beat
      |
      +--> periodically re-enqueues due events and stale delivery leases
```

Delivery is intentionally **at least once**. Receivers must verify the HMAC over the raw body, confirm the signed JSON envelope's `id` matches `X-Webhook-Id`, and deduplicate using the **verified envelope ID** (not an unsigned header alone).

## Local setup

The local Docker services use non-default host ports so they can coexist with other PostgreSQL and Redis installations:

- PostgreSQL: `localhost:5434` -> container `5432`
- Redis: `localhost:6380` -> container `6379`

```bash
cp .env.example .env
uv sync
docker compose up -d postgres redis
uv run python manage.py migrate
```

Before creating destinations, privately configure `WEBHOOK_SIGNING_KEYS` in
`.env` as described in [signing-key operations](docs/SIGNING_KEY_OPERATIONS.md).
There is no built-in development or production encryption key.

Create or reuse a local account/project and issue a project API key:

```bash
uv run python manage.py bootstrap_project
```

The command prints a key beginning with `whrk_`. Copy it immediately. The raw key is not stored in the database and cannot be recovered later.

For an existing pre-multitenancy database, migration `0002` assigns existing endpoints to:

```text
Account: legacy
Project: default
```

The default `bootstrap_project` command reuses that same tenant and issues a new key for it.

Issue additional keys later with:

```bash
uv run python manage.py issue_api_key \
  --account-slug legacy \
  --project-slug default \
  --name "Production API key" \
  --expires-days 90
```

Run the local processes in separate terminals:

```bash
# API
uv run python manage.py runserver 8006

# Delivery workers
uv run celery -A config worker -l info

# Recovery/reconciliation scheduler
uv run celery -A config beat -l info
```

Celery Beat is required for periodic delivery reconciliation. The worker still performs normal retries itself; Beat provides recovery when task publication is interrupted or a worker leaves a stale delivery lease.

## Environment

Important local values from `.env.example`:

```env
POSTGRES_PORT=5434
POSTGRES_HOST_PORT=5434
POSTGRES_CONN_MAX_AGE=60
# POSTGRES_SSLMODE=require

REDIS_HOST_PORT=6380
CELERY_BROKER_URL=redis://localhost:6380/0
CELERY_RESULT_BACKEND=redis://localhost:6380/1
CACHE_URL=redis://localhost:6380/2

WEBHOOK_API_RATE=600/min
WEBHOOK_MAX_ATTEMPTS=6
WEBHOOK_REQUEST_TIMEOUT_SECONDS=10
WEBHOOK_DELIVERY_LEASE_SECONDS=60
WEBHOOK_MAX_PAYLOAD_BYTES=262144
WEBHOOK_MAX_RESPONSE_BODY_BYTES=4096
WEBHOOK_EVENT_RETENTION_DAYS=30
WEBHOOK_RECONCILE_INTERVAL_SECONDS=60
WEBHOOK_RECONCILE_BATCH_SIZE=500
```

Development can use an in-memory cache; production defaults to the private `redis` service for caching and Celery. A custom Redis endpoint may still be provided via `CACHE_URL`, `CELERY_BROKER_URL` and `CELERY_RESULT_BACKEND`. In Coolify, production requires `DATABASE_URL`, `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS` and a privately provisioned `WEBHOOK_SIGNING_KEYS` keyring: the Compose file fixes `DJANGO_DEBUG=0`, and Django refuses to use SQLite in production.

`POSTGRES_SSLMODE` is optional because local PostgreSQL normally does not use TLS. Set the value required by your production database provider, for example `require` or a stricter mode supported by your deployment.

## Receive webhooks from external services

The optional **inbound gateway** lets you receive one signed webhook and route
it to the correct application, or to multiple destinations. It is provider-neutral:
connect an existing service or your own backend, use event rules or trusted
reference bindings, and let the existing signed delivery/retry engine handle
the rest.

**Easy setup:** create a destination in the dashboard, connect a sender, select
the destination, then copy the generated gateway URL into your sender's webhook
configuration. The initial routing rule is created automatically.

For a shared sender serving several websites, add more destinations and use
**Advanced routing** for type-based subscriptions or per-event reference
registration from a trusted backend.

Read [Inbound gateway quickstart](docs/universal-ingress.md) or run the
copyable examples under `examples/python/` and `examples/javascript/`.

The gateway is deliberately **disabled by default** until secrets, tests,
outbound filtering and an independent security review are ready. Existing
outbound-webhook deployments are unaffected by the disabled feature.

## Five-minute setup

1. Open `/app/register/` to create a workspace.
2. Sign in to `/app/`, create a project, and add your public webhook destination URL.
3. Generate a project API key and copy it when it appears.
4. Send an example event with the copyable request shown in the dashboard, or use **Send test event** to verify delivery.
5. Review statuses and attempts under **Recent activity**.

The dashboard handles account management, project selection, endpoint setup, and credentials. Applications only need their project API key to send events to `POST /api/v1/events/`.

The `/control/v1/` routes remain available for users who want to automate setup.

Workspace owners can delete a project from its dashboard or with `DELETE /control/v1/projects/{project_id}/`. Deletion removes the project from the workspace and disables its credentials and destinations. Hookstride retains delivery and billing records. The project slug stays reserved within the workspace.

## Authentication

Every `/api/v1/` request requires a project API key:

```http
Authorization: Bearer whrk_<prefix>_<secret>
```

API keys are scoped to exactly one project. A key from one project cannot list, fetch, create, replay, or modify another project's resources.

## API

```http
GET  /
GET  /health/
GET  /ready/
GET  /docs/

GET  /api/v1/project/
GET  /api/v1/usage/

GET  /api/v1/endpoints/
POST /api/v1/endpoints/
GET  /api/v1/endpoints/{id}/
PATCH /api/v1/endpoints/{id}/
POST /api/v1/endpoints/{id}/rotate-secret/

GET  /api/v1/events/
POST /api/v1/events/
GET  /api/v1/events/{id}/
POST /api/v1/events/{id}/replay/

GET  /api/v1/stats/
GET  /api/v1/delivery-metrics/?days=7
```

Delivery metrics include a project-scoped `queue` snapshot: pending work due
now versus scheduled retries, active versus expired worker leases, and the
oldest pending/due/expired ages. Queue measurements include **all current
work**, even when it was accepted before the selected 1/7/30-day reporting
window. A scheduled retry is not overdue. Empty ages are `null`.
These measurements perform no billing writes and contain no payloads or
destination URLs. They complement external monitoring; they are not an SLA.

`/health/` is a lightweight liveness endpoint. `/ready/` verifies database and cache access and returns `503` when dependencies are unavailable.

The developer documentation is available at `/docs/` (also at `/`). It supports endpoint search, copyable cURL/JavaScript/Python examples, and dark mode.

List endpoints and events are paginated. Events can currently be filtered with:

```text
?status=delivered
?event_type=payment.completed
?endpoint=<endpoint-uuid>
```

An invalid endpoint UUID filter returns `400` rather than propagating a database conversion error.

## Create an endpoint

```bash
curl -X POST http://127.0.0.1:8006/api/v1/endpoints/ \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Production receiver",
    "url": "https://example.com/webhooks"
  }'
```

The create response includes `signing_secret`. Normal endpoint reads do not expose it again. If a secret must be replaced, rotate it explicitly.

## Send an event

```bash
curl -X POST http://127.0.0.1:8006/api/v1/events/ \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: order-123-payment-completed" \
  -d '{
    "endpoint": "ENDPOINT_UUID",
    "event_type": "payment.completed",
    "payload": {
      "payment_id": "pay_123",
      "amount": 250,
      "currency": "GHS"
    }
  }'
```

The first successful ingest returns `201 Created`. Repeating the same endpoint, body, and `Idempotency-Key` returns the original event with `200 OK` and does not enqueue another delivery or consume additional event allowance.

Event types must be 1–160 printable ASCII characters, since they also appear
in HTTP headers. Payload text supports Unicode. Invalid Unicode, null
characters and non-finite JSON numbers are rejected before persistence or
quota consumption, including in fan-out and verified inbound requests.

Reusing the same idempotency key with different event data returns `409 Conflict`.

## Usage and quotas

Each newly accepted event, including a manual replay, increments `events_ingested` for the current month. Delivery attempts and terminal outcomes are also metered.

```bash
curl \
  -H "Authorization: Bearer $API_KEY" \
  http://127.0.0.1:8006/api/v1/usage/
```

Example response:

```json
{
  "period_start": "2026-09-01",
  "events_ingested": 125,
  "delivery_attempts": 142,
  "events_delivered": 120,
  "events_failed": 3,
  "event_quota": 10000,
  "events_remaining": 9875,
  "updated_at": "2026-09-13T22:30:00Z"
}
```

The project usage API reports calendar-month delivery activity and the current combined spendable workspace balance, including eligible Flex credits. Historical rows retain monthly activity counts; their allowance fields describe the current live entitlement, not past balances. For the separate plan allowance and Flex balance, use `GET /control/v1/projects/{project_id}/usage/` and its `allowance` object. Free resets each calendar month; Team provides 100,000 units per verified 30-day period; eligible Flex credits carry forward. Team units are used before eligible Flex credits. Exhausted quota returns `429 EVENT_QUOTA_EXCEEDED`; exhausted Flex credits return `402 EVENT_CREDITS_EXHAUSTED`. Idempotent duplicates and automatic retries do not consume another unit. See [Team prepaid periods and optional renewal](docs/TEAM_PREPAID_RENEWAL.md).

## Replay an event

Only terminal events can be replayed:

```bash
curl -X POST http://127.0.0.1:8006/api/v1/events/EVENT_UUID/replay/ \
  -H "Authorization: Bearer $API_KEY"
```

Replay creates a new event linked through `replayed_from`, preserving the original event and attempt history. A replay counts as a newly ingested event for quota purposes.

## Rotate an endpoint signing secret

```bash
curl -X POST http://127.0.0.1:8006/api/v1/endpoints/ENDPOINT_UUID/rotate-secret/ \
  -H "Authorization: Bearer $API_KEY"
```

The new secret is returned in that response. Rotation takes effect immediately.

## Outbound webhook format

The delivery body is JSON shaped like:

```json
{
  "created_at": "2026-09-13T21:38:02.419815+00:00",
  "data": {
    "payment_id": "pay_123"
  },
  "id": "4cc3a889-5117-4de5-a1a2-340dc7c760bc",
  "type": "payment.completed"
}
```

Every request includes:

```text
X-Webhook-Id
X-Webhook-Event
X-Webhook-Timestamp
X-Webhook-Signature
```

The signature is:

```text
v1 = hex(HMAC-SHA256(signing_secret, timestamp + "." + raw_request_body))
```

Receivers should verify the signature against the exact raw request body and reject timestamps outside their chosen tolerance window. Receivers should also deduplicate using `X-Webhook-Id`; webhook delivery is intentionally at-least-once.

## Retry and recovery policy

Default retry delays are:

```text
Attempt 1 failure -> 30 seconds
Attempt 2 failure -> 2 minutes
Attempt 3 failure -> 10 minutes
Attempt 4 failure -> 1 hour
Attempt 5 failure -> 6 hours
Attempt 6 failure -> terminal failed
```

Retries are performed for network failures and transient HTTP responses:

```text
408
409
425
429
5xx
```

`Retry-After` is respected when present, capped at 24 hours. Other `4xx` responses are treated as permanent failures and are not repeatedly retried.

A failure while reading an error response's diagnostic body does not change
that status classification or discard an already-received `Retry-After`.
An interrupted `2xx` response still follows the existing conservative retry
policy, so receivers must remain idempotent.

The payload format and authentication mode are fixed on the first delivery
lease, including the default signed envelope. Later contract changes,
contract deletion or an inbound feature pause do not change the body of an
existing retry. Required credentials may rotate within the same auth mode;
removing them or switching modes fails the old event without sending it
under a different authentication scheme. Retain the credential encryption
key while draining such events, even when pausing inbound configuration.

Before sending, a worker claims a short-lived database delivery lease. The database transaction is released before network I/O, so an outbound timeout does not hold a row lock for the duration of the request. If a worker dies, the lease eventually expires and the periodic reconciler can re-enqueue the event. This reduces stuck deliveries while preserving at-least-once semantics.

The reconciler also re-enqueues due pending events. That closes the common gap where an event commits successfully but publishing its Celery task is interrupted.

## Data retention

Terminal events can be pruned without touching pending or delivering events:

```bash
uv run python manage.py prune_webhook_data --dry-run
uv run python manage.py prune_webhook_data
```

The default retention window is controlled by `WEBHOOK_EVENT_RETENTION_DAYS`. Production should schedule this command with cron, a platform scheduler, or another periodic job.

## Security behavior

- API keys are never stored in plaintext.
- API keys can be revoked from Django admin.
- Disabled projects/accounts invalidate their API keys.
- Webhook destinations must resolve only to public IP addresses.
- Outbound redirects are disabled.
- Endpoint signing secrets are hidden from normal API reads.
- Event payloads are limited by `WEBHOOK_MAX_PAYLOAD_BYTES`.
- API requests are throttled per project.
- Receiver response bodies are streamed and only the first `WEBHOOK_MAX_RESPONSE_BODY_BYTES` bytes are retained for diagnostics.
- Production configuration fails closed when required secret/database/cache/broker settings are missing.
- HTTPS redirect, secure cookies, HSTS subdomains, and HSTS preload are independently configurable.

For high-security production deployment, outbound webhook traffic should additionally pass through a controlled egress layer. DNS validation in application code reduces SSRF risk but cannot by itself eliminate every DNS-rebinding or network-level attack.

## Coolify readiness and maintenance

`/docker-compose.coolify.yml` is the **only production Docker Compose file**
for Git-based Coolify deployment. It reads required secrets from Coolify's
Environment Variables, forces `DJANGO_DEBUG=0`, and refuses to boot without
the PostgreSQL connection settings. It runs the API, one-shot migrations,
a gevent worker, one Beat scheduler and private persistent Redis. It does not
publish port 8000 on the host.

**Existing Coolify deployment:** If the Compose file location is still
`/docker-compose.production.yml`, change it to
`/docker-compose.coolify.yml` **before redeploying**. Keep the same Coolify
resource/project, existing Neon database credentials and `redis_data`
volume; never delete volumes or create a new database to fix this. Ensure
`DATABASE_URL`, `DJANGO_ALLOWED_HOSTS`, and `DJANGO_SECRET_KEY` are
present in Coolify's Environment Variables. Provision `WEBHOOK_SIGNING_KEYS`
for every app service before deploying this revision, then follow the
[fleet upgrade/backfill runbook](docs/SIGNING_KEY_OPERATIONS.md). No separate `POSTGRES_*`
variables are needed. See `docs/deploy-coolify.md`.

The service also exposes `GET /status/` to report DB/cache readiness plus
the Beat-to-worker heartbeat (60-second task interval, 180-second freshness
window). Beat schedules daily cleanup of expired **terminal** events, while
retaining pending/in-flight deliveries.

## Production container

Build the API image:

```bash
docker build -t webhook-reliability-api .
```

Before starting a new release, run migrations once:

```bash
uv run python manage.py migrate
```

The default container command starts Gunicorn on port `8000`. Run the API, Celery worker, and Celery Beat as separate processes/containers from the same image/codebase:

```bash
gunicorn config.wsgi:application \
  --bind 0.0.0.0:8000 \
  --workers 3 \
  --timeout 30 \
  --access-logfile - \
  --error-logfile -

celery -A config worker -l info
celery -A config beat -l info
```

For a reverse-proxy deployment, configure production settings explicitly, for example:

```env
DJANGO_DEBUG=0
DJANGO_SECRET_KEY=<long-random-production-secret>
DJANGO_ALLOWED_HOSTS=api.hookstride.com
DJANGO_TRUST_PROXY_SSL_HEADER=1
DJANGO_SECURE_SSL_REDIRECT=1
DJANGO_SESSION_COOKIE_SECURE=1
DJANGO_CSRF_COOKIE_SECURE=1
DJANGO_SECURE_HSTS_SECONDS=31536000
DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS=0
DJANGO_SECURE_HSTS_PRELOAD=0

DATABASE_URL=<existing-Neon-PostgreSQL-URL-with-SSL>

# Coolify provides internal Redis, queue and cache defaults automatically.
```

HTTPS redirect defaults are defined in `config/settings.py`: enabled in production and disabled in local DEBUG mode. Coolify does not need a `DJANGO_SECURE_SSL_REDIRECT` value. Only enable proxy SSL trust when the application is actually behind a trusted reverse proxy that sets `X-Forwarded-Proto` correctly. Only enable HSTS subdomains/preload after confirming that every relevant subdomain is HTTPS-only and that you want the associated browser behavior.

### Coolify Docker Compose networking

For deployment in Coolify, select `/docker-compose.coolify.yml` and choose
**Docker Compose** for the build pack. Add
`https://api.hookstride.com` under **Domains** for the `api` service,
with **internal port 8000**. The apex `https://hookstride.com` is
reserved for the Cloudflare frontend Worker.
Coolify's proxy handles external HTTPS traffic and forwards it to the API's
container. The Compose file intentionally uses `expose: ["8000"]`
rather than `ports:` to avoid conflicts with other services already using
port 8000 on the host. Redis, Celery worker, and Beat have no public ports.

If Coolify requires an internal-port hint, use
`https://api.hookstride.com:8000`; visitors browse
`https://api.hookstride.com` without a port suffix.

After changing the Compose file in Git, reload/refresh its source
configuration in Coolify, save the domain association to the `api` service,
and click **Deploy**. An existing deployment that rendered the old Compose
configuration must be refreshed before it will use the updated port settings.

## Coolify production deployment

`.github/workflows/coolify.yml` triggers production deployment **only after**
the `CI` workflow succeeds for the latest commit on `main`. The `CI`
workflow must pass tests, Django checks, lint, and a production Docker build.
Pull requests and stale CI runs do not trigger deployment.

### One-time setup

1. In the Coolify instance, enable API access under **Settings > Advanced**, if disabled.
2. Open the **production application > Webhooks** and copy its
   **Deploy Webhook (auth required)**. It should point to
   `https://<coolify-host>/api/v1/deploy?uuid=<production-app-uuid>&force=false`.
3. Under **Keys & Tokens > API Tokens**, create an API token with **Deploy**
   permission only.
4. In GitHub, open **Settings > Secrets and variables > Actions** and add
   repository secrets `COOLIFY_WEBHOOK` (the full authenticated webhook URL)
   and `COOLIFY_TOKEN` (the token value). Do not commit either value.
5. In Coolify, configure this application to track the repository's `main`
   branch and disable **Deploy on push (webhooks)** for the production app, so
   Coolify does not bypass the CI gate. The action triggers deployment directly.

Coolify builds/deploys from its configured source after the authenticated
request. The workflow confirms that Coolify accepted the request; **check Coolify
deployment logs and health checks** for the resulting deployment status.

GitHub Actions runners must be available for both workflows. If `CI` fails
or cannot start, deployment is intentionally skipped. The deploy webhook must be
reachable over HTTPS from GitHub-hosted runners; a local-only Coolify dashboard
or SSH tunnel will not work.

## Tests and CI

```bash
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py spectacular --file /tmp/schema.yml --validate --fail-on-warn
uv run ruff check .
uv run pytest
```

CI runs system checks, migration checks, warning-free OpenAPI validation,
Django deployment checks, linting and the full test suite on repository branch
pushes. A successful test job on `main` also gates the production Docker build.

For real database concurrency coverage, use a **disposable PostgreSQL test
database** whose user can create test databases. SQLite cannot validate row
locks; PostgreSQL-specific tests are explicitly skipped there:

```bash
DATABASE_URL="$HOOKSTRIDE_TEST_DATABASE_URL" uv run pytest tests/test_postgres_reliability.py
```

See
[`docs/RELIABILITY_AUDIT_2026_11_10.md`](docs/RELIABILITY_AUDIT_2026_11_10.md)
for the dated capability assessment and unresolved release gates.

## Product direction

Hookstride exposes its provider-agnostic delivery engine through its direct API.

The repository includes a customer-facing dashboard, prepaid GHS billing,
a CLI, bounded fan-out, optional incoming routing and delivery contracts.
Optional features and release tooling in source do not establish that they
are enabled or independently validated in production.

Operators with access to this repository can run the Docker image and Compose
deployment on their own infrastructure. That deployment path is distinct from
offering a licensed, supported public self-hosted edition; see
[`docs/deploy-coolify.md`](docs/deploy-coolify.md) for the existing operator guide.
