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

- Python 3.14
- Django 6.1
- Django REST Framework 3.18
- PostgreSQL
- Redis
- Celery 5.6
- uv

## Local setup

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

## Initial API

```http
GET /health/
POST /api/v1/events/
```

More endpoints, API-key authentication, replay controls, delivery analytics, and SDKs will be added incrementally.
