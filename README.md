# Webhook Reliability API

Reliable webhook delivery infrastructure for developers and SaaS products.

## MVP goals

- Accept webhook events through a stable REST API
- Persist events before delivery
- Deliver asynchronously through Celery
- Retry failures with exponential backoff
- Sign outbound requests with HMAC SHA-256
- Record every delivery attempt
- Mark permanently failed events for replay/dead-letter handling
- Keep the core provider-agnostic

## Stack

- Python 3.14.6
- Django 6.1
- Django REST Framework 3.18
- PostgreSQL
- Redis
- Celery 5.6
- uv

## Local setup

The local Docker services deliberately use non-default host ports so they can run alongside other PostgreSQL and Redis instances:

- PostgreSQL: `localhost:5434` -> container `5432`
- Redis: `localhost:6380` -> container `6379`

```bash
cp .env.example .env
docker compose up -d postgres redis
uv sync
uv run python manage.py migrate
uv run python manage.py runserver
```

In another terminal:

```bash
uv run celery -A config worker -l info
```

If `.env` was created before the port defaults changed, update it to:

```env
POSTGRES_PORT=5434
POSTGRES_HOST_PORT=5434
REDIS_HOST_PORT=6380
CELERY_BROKER_URL=redis://localhost:6380/0
CELERY_RESULT_BACKEND=redis://localhost:6380/1
```

## Initial API

```http
GET /health/
GET|POST /api/v1/endpoints/
GET|POST /api/v1/events/
GET /api/v1/events/{id}/
GET /api/v1/stats/
```

API requests use bearer authentication through `WEBHOOK_API_KEY`. Event creation supports the `Idempotency-Key` header.
