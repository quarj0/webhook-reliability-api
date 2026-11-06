# Hookstride Support

Support lives in the existing Django API and Next.js frontend. Public visitors
can ask documentation questions, and authenticated workspace members can request
read-only diagnostics for their own projects. Staff-only ticket management is
restricted to Django staff users with valid control-plane authentication.

## Backend development configuration

- `SUPPORT_AI_API_KEY`: enables the assistant. Add only to Coolify, never to
  browser or repository variables.
- `SUPPORT_AI_MODEL`: defaults to `gpt-6-luna` for cost-effective support conversations; configure another supported model if needed.
- `SUPPORT_AI_BASE_URL`: defaults to `https://api.openai.com/v1` and must use HTTPS.
- `SUPPORT_CONVERSATION_RETENTION_DAYS`: 30 days by default. Celery Beat
  purges expired conversations not linked to an open or historical ticket.
  Ticket-linked context remains until support ticket retention is reviewed.
- `SUPPORT_NOTIFICATION_EMAIL`: inbox for human escalations; defaults to the
  existing `HOOKSTRIDE_SUPPORT_EMAIL`.
- Existing `RESEND_API_KEY` and `AUTH_EMAIL_FROM` send ticket confirmations,
  replies and status updates.
- Existing Redis cache, Celery worker and beat enforce rate limits and deliver
  the persisted email outbox. Resend Receiving is not needed.

Coolify backend-dev uses `docker-compose.api-dev.yml`. Its explicit container
environment mapping passes `SUPPORT_AI_API_KEY`, `SUPPORT_AI_MODEL`, and
`SUPPORT_AI_BASE_URL` only to the API service, and passes
`SUPPORT_NOTIFICATION_EMAIL` to the app services. The Celery worker uses the
existing restricted HTTPS-only egress proxy to reach Resend; it has no direct
Internet access. Store secrets only in the backend-dev Coolify environment.

Migrate the backend-dev database before enabling this feature. No additional
database, cache or SMTP service is required.

Retrieval reads an allowlist of repository docs and rebuilds its small index
from the checked-in files at runtime. Deploy documentation updates to refresh
answers. Customer chat and resolved-ticket content are **not** ingested into
shared knowledge. Proposed improvements require review and sanitization first.

## API

- `POST /control/v1/support/ai/`: stream responses as server-sent events.
- `GET /control/v1/support/ai/?conversation=<signed-token>`: conversation history.
- `POST /control/v1/support/feedback/`: mark a response useful/not useful.
- `POST /control/v1/support/tickets/`: create a durable support ticket.
- `GET /control/v1/support/admin/tickets/`: staff-only queue.
- `GET/POST /control/v1/support/admin/tickets/<uuid>/`: staff review, internal
  notes, replies and status updates.
- The existing `POST /control/v1/support/contact/` remains available.

## Release checks

Run `uv run python manage.py makemigrations --check --dry-run`,
`uv run python manage.py check`, `uv run pytest tests/test_support_system.py`,
and the full backend test suite. Test the frontend typecheck, Vinext build, and
mobile/desktop UI.

Verify production-like Redis rate limiting, correct authentication, private
project isolation, model failures, failed Resend calls, Celery retries, help
escalations, and staff authorization. Do not merge to main before real
backend-dev/frontend-dev integration testing and security review.
