# Webhook Reliability API

Reliable, project-isolated webhook delivery infrastructure for developers and SaaS products.

The service accepts an event, persists it before delivery, queues it through Celery, signs the outbound request, retries transient failures, records every attempt, and supports manual replay of terminal events.

## Current capabilities

- Multi-tenant `Account -> Project -> API key` isolation
- Project API keys stored only as SHA-256 digests
- API key revocation, expiry support, and last-used tracking
- Project-scoped endpoints, events, statistics, and replay
- HMAC SHA-256 webhook signatures
- Durable event persistence before delivery
- Celery + Redis asynchronous delivery
- Retry backoff with `Retry-After` support
- Idempotent event ingestion through `Idempotency-Key`
- Idempotency conflict detection
- Delivery-attempt audit trail
- Endpoint signing-secret rotation
- SSRF protection for webhook destinations
- Redirects disabled for outbound delivery
- Payload-size limits
- Per-project API throttling
- Pagination and basic event filtering
- Django admin for operational visibility

## Stack

- Python 3.14.6
- Django 6.1
- Django REST Framework 3.18
- PostgreSQL
- Redis
- Celery 5.6
- httpx
- uv

## Architecture

```text
Client application
      |
      | POST /api/v1/events/
      v
Django REST API
      |
      | persist event
      v
PostgreSQL
      |
      | enqueue after transaction commit
      v
Redis -> Celery worker
      |
      | signed HTTP POST
      v
Customer webhook endpoint
      |
      +--> 2xx  -> delivered
      |
      +--> transient failure -> retry
      |
      +--> permanent failure -> failed / replayable
```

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

Start Django:

```bash
uv run python manage.py runserver 8006
```

Start Celery in another terminal:

```bash
uv run celery -A config worker -l info
```

## Environment

Important local values from `.env.example`:

```env
POSTGRES_PORT=5434
POSTGRES_HOST_PORT=5434
REDIS_HOST_PORT=6380
CELERY_BROKER_URL=redis://localhost:6380/0
CELERY_RESULT_BACKEND=redis://localhost:6380/1
CACHE_URL=redis://localhost:6380/2

WEBHOOK_API_RATE=600/min
WEBHOOK_MAX_ATTEMPTS=6
WEBHOOK_REQUEST_TIMEOUT_SECONDS=10
WEBHOOK_MAX_PAYLOAD_BYTES=262144
```

When `CACHE_URL` is not set, Django falls back to an in-memory cache. Production should use Redis so project throttling works consistently across multiple API processes.

## Authentication

Every `/api/v1/` request requires a project API key:

```http
Authorization: Bearer whrk_<prefix>_<secret>
```

API keys are scoped to exactly one project. A key from one project cannot list, fetch, create, replay, or modify another project's resources.

## API

```http
GET  /health/

GET  /api/v1/project/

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

List endpoints and events are paginated. Events can currently be filtered with:

```text
?status=delivered
?event_type=payment.completed
?endpoint=<endpoint-uuid>
```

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

The first successful ingest returns `201 Created`. Repeating the same endpoint, body, and `Idempotency-Key` returns the original event with `200 OK` and does not enqueue another delivery.

Reusing the same idempotency key with different event data returns `409 Conflict`.

## Replay an event

Only terminal events can be replayed:

```bash
curl -X POST http://127.0.0.1:8006/api/v1/events/EVENT_UUID/replay/ \
  -H "Authorization: Bearer $API_KEY"
```

Replay creates a new event linked through `replayed_from`, preserving the original event and attempt history.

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

## Retry policy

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

## Security behavior

- API keys are never stored in plaintext.
- API keys can be revoked from Django admin.
- Disabled projects/accounts invalidate their API keys.
- Webhook destinations must resolve only to public IP addresses.
- Outbound redirects are disabled.
- Endpoint signing secrets are hidden from normal API reads.
- Event payloads are limited by `WEBHOOK_MAX_PAYLOAD_BYTES`.
- API requests are throttled per project.
- Response bodies captured for diagnostics are truncated to 4,000 characters.

For high-security production deployment, outbound webhook traffic should additionally pass through a controlled egress layer. DNS validation in application code reduces SSRF risk but cannot by itself eliminate every DNS-rebinding or network-level attack.

## Tests

```bash
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run ruff check .
uv run pytest
```

CI runs the same checks for pull requests and `main`.

## Product direction

The core delivery engine is intentionally provider-agnostic. It can be exposed directly as a SaaS API, placed behind RapidAPI, or reused later as the webhook subsystem for a unified payment-gateway API.
