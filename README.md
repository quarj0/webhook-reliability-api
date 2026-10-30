# Webhook Reliability API

Reliable, project-isolated webhook delivery infrastructure for developers and SaaS products.

The service accepts an event, persists it before delivery, meters usage, queues delivery through Celery, signs outbound requests, retries transient failures, records every attempt, self-recovers stale/due deliveries, and supports manual replay of terminal events.

## Current capabilities

### Universal inbound gateway (new)

- Signed incoming webhook ingestion for **custom apps, Paystack, GitHub and Stripe**
- Separate source registration, project-owned event subscriptions and JSON-field filters
- Trusted transaction-reference routing for shared external service accounts
- Durable inbound event deduplication and atomic fan-out to multiple endpoints
- Inbound event history, safe redispatch after routing updates, and retention cleanup
- One ingress event counted once, irrespective of destination count
- Complete [universal inbound webhook guide](docs/universal-ingress.md)

**Universal inbound management endpoints** under `/api/v1/`: `sources/`,
`routes/`, `reference-bindings/`, `inbound-events/`. **Public
signed receiver**: `POST /ingest/v1/<source_uuid>/`.

**Status:** universal ingestion is implemented on the feature branch but
requires CI, deployment validation, KMS-based secret encryption and enforced
network egress controls before being marketed as fully production-ready
infrastructure for third-party customers.


- Multi-tenant `Account -> Project -> API key` isolation
- Project API keys stored only as SHA-256 digests
- API key revocation, expiry support, and last-used tracking
- Project-scoped endpoints, events, statistics, usage, and replay
- Monthly event metering and optional per-project quotas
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
- OpenAPI schema and Swagger UI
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

Delivery is intentionally **at least once**. Receivers should deduplicate with `X-Webhook-Id`.

## Developer documentation

The first-party documentation is available at **`/docs/`** with a responsive
guide, live OpenAPI endpoint browser, search, cURL/JavaScript/Python examples,
copy controls and dark mode. It follows Lodvex's guide/reference workflow but
has a distinct violet-and-ivory visual identity and independent typography.

- **`/docs/`** — branded developer guides and API reference.
- **`/docs/swagger/`** — interactive Swagger UI (preserved separately).
- **`/schema/?format=json`** — the live machine-readable OpenAPI schema.
- **`/status/`** — operational health JSON.

Documentation is public; do not enter secrets into the HTTP-only generated
Coolify staging domain. Use HTTPS for authenticated integration tests.

## Coolify + Supabase deployment

Coolify requires only three deployment values: `DATABASE_URL` (Supabase
Session pooler), `DJANGO_SECRET_KEY`, and `DJANGO_ALLOWED_HOSTS`.
Redis, delivery policy, worker defaults and security configuration live in
the Docker Compose and Django settings files, **not** in Coolify variables.

The application is deployed from `docker-compose.coolify.yml`. See the
[Coolify/Supabase deployment guide](docs/deploy-coolify.md) for environment
variables, domain and migration instructions.

```env
DATABASE_URL=postgresql://postgres.PROJECT_REF:ENCODED_PASSWORD@POOLER_HOST:5432/postgres?sslmode=require
```

Store the actual connection string in Coolify as a secret, never in Git.

## Local setup

Local development uses SQLite unless you explicitly configure
`DATABASE_URL`. The local Docker Compose file starts **only Redis** on
`127.0.0.1:6380`; no local PostgreSQL container or database credentials are
required.

```bash
uv sync
docker compose up -d redis
uv run python manage.py migrate
```

Optionally, copy `.env.example` to `.env` and set `DATABASE_URL` if you
want to use a dedicated remote development PostgreSQL database.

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

## Configuration

App policy lives in [Django settings](config/settings.py). The production
stack requires just `DATABASE_URL`, `DJANGO_SECRET_KEY`, and
`DJANGO_ALLOWED_HOSTS`. It uses the private Redis Compose service for
Celery and cache, with default rate limits, quotas, retries and retention
configured in code. **Do not set split PostgreSQL variables or duplicate
Redis credentials in Coolify.**

Local development needs no `.env` at all unless opting into a remote database.

## Authentication

Every `/api/v1/` request requires a project API key:

```http
Authorization: Bearer whrk_<prefix>_<secret>
```

API keys are scoped to exactly one project. A key from one project cannot list, fetch, create, replay, or modify another project's resources.

## API

```http
GET  /health/
GET  /ready/
GET  /schema/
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
```

`/health/` is a lightweight liveness endpoint. `/ready/` verifies database and cache access and returns `503` when dependencies are unavailable.

Interactive API documentation is available at `/docs/`; the OpenAPI document is exposed at `/schema/`.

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

The first successful ingest returns `201 Created`. Repeating the same endpoint, body, and `Idempotency-Key` returns the original event with `200 OK` and does not enqueue another delivery or consume additional monthly quota.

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

`Project.monthly_event_quota` is optional. When configured and exhausted, new events return `429` with code `EVENT_QUOTA_EXCEEDED`. Existing idempotent requests can still retrieve their original event without being charged again.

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

## Deploy on Coolify (Contabo) with Supabase

A Git-based Docker Compose setup is now provided at
[`docker-compose.coolify.yml`](docker-compose.coolify.yml). It runs the API,
gevent worker, Celery Beat, one-shot migrations, and private persistent Redis
as a managed stack, using Coolify environment variables rather than a
repository `.env.production` file.

See [the Coolify deployment runbook](docs/deploy-coolify.md) for setup,
required variables, domain routing, deployment checks, and an end-to-end
webhook smoke test. Do not expose Redis or port 8000 directly to the internet.

- `/health/`: lightweight API liveness
- `/ready/`: database and cache readiness (for container health checks)
- `/status/`: operational status of database, cache, **and** a live Beat-to-worker
  heartbeat; reports HTTP 503 if the pipeline has not run recently

The worker heartbeat runs every 60 seconds (180-second freshness window).
Celery Beat also schedules safe pruning of terminal events once daily.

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

When deploying with Coolify, provide three environment values in its Secrets
UI (the application itself fixes all non-secret defaults):

```env
DJANGO_SECRET_KEY=<long-random-secret>
DJANGO_ALLOWED_HOSTS=<generated-hostname-without-scheme>
DATABASE_URL=postgresql://postgres.PROJECT_REF:ENCODED_PASSWORD@POOLER_HOST:5432/postgres?sslmode=require
```

For a generated HTTP-only `sslip.io` domain, the app automatically disables
the HTTPS redirect and HSTS for **unauthenticated staging checks only**.
Never transmit API keys or real webhook events until HTTPS is configured.

## Tests and CI

```bash
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py spectacular --file /tmp/schema.yml --validate --fail-on-warn
uv run ruff check .
uv run pytest
```

CI runs system checks, migration checks, warning-free OpenAPI validation, Django deployment checks, linting, the full test suite, and a production Docker build for pull requests and `main`.

## Product direction

The core delivery engine is provider-agnostic. It can be exposed directly as a SaaS API, placed behind RapidAPI, or reused as the webhook subsystem for a unified payment-gateway API.

This phase deliberately stops at the commercial API backend boundary. A customer-facing dashboard, billing-provider integration, and platform-specific RapidAPI identity/metering can be layered on top without changing the delivery core.
