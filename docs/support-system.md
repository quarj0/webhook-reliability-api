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
- `SUPPORT_EMAIL_FROM`: optional verified sender for branded ticket emails,
  for example `Hookstride Support <support@hookstride.com>`. If omitted,
  the existing `AUTH_EMAIL_FROM` is used. Authentication codes and invitations
  keep their existing sender and delivery implementation.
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

The AI client supports only reviewed OpenAI-compatible HTTPS endpoints. The
backend administrator may select **OpenAI**, **Groq** or **OpenRouter** using
`SUPPORT_AI_API_KEY`, `SUPPORT_AI_MODEL` and `SUPPORT_AI_BASE_URL`; a
Gemini OpenAI-compatible endpoint is also permitted. Never expose a provider
key to browser code or let a customer choose the provider URL.

For a free-tier **development** option similar to VoteEasy, configure a Groq
Cloud API key and set:

```env
SUPPORT_AI_BASE_URL=https://api.groq.com/openai/v1
SUPPORT_AI_MODEL=openai/gpt-oss-20b
SUPPORT_AI_API_KEY=<Groq key stored only in Coolify>
```

Groq's Free Plan has per-model request and token limits; exceeding them causes
rate-limit failures, not automatically paid requests. Check the provider's
current data handling terms and limits before sending real support chats.
OpenRouter offers a separate `openrouter/free` option at
`https://openrouter.ai/api/v1`, but its free request limit is tighter.
Do not assume free tiers guarantee uninterrupted production support.

Migrate the backend-dev database before enabling this feature. No additional
database, cache or SMTP service is required.

## Customer-support disclosure boundary

Hookstride Support must not act as a repository/documentation explorer. Its only
retrieval source is the explicitly reviewed customer guide in
`apps/support/customer_knowledge.md`, which is mapped to public product pages.
Do not feed internal README instructions, deployment runbooks, source files,
database configuration, support tickets or customer messages into public RAG.
Knowledge changes need review for accuracy and sensitive details.

The support assistant may discuss documented product behavior, webhook setup,
authorized high-level delivery status, published pricing, and next steps for
troubleshooting. It must decline repository URLs, internal APIs, infrastructure,
database engines, hosting details, logs, environment variables, model/system
prompts, credentials, bypass instructions and another customer's information.
Payment disputes, refunds, sensitive account recovery, and security incidents
should be routed to a support ticket.

Requests for internal information are denied before model inference. Generated
responses are buffered fully and checked by server-side disclosure rules before
any model text is sent to the browser. Only approved in-product references are
returned. Previously persisted unsafe AI answers are also masked in conversation
history. This intentionally trades token-by-token streaming latency for a
pre-disclosure security boundary; the transport remains SSE.

Neither prompt instructions nor pattern matching alone guarantees confidentiality.
No actual secrets, private infrastructure documentation or unapproved data should
be supplied as model context. Review logs and persisted historical conversations
for previously generated unsafe content; redact/purge where required by policy.
Run regression tests and manual adversarial evaluation before production rollout.

## Capabilities and safe diagnostics

Questions such as "How can you help me?" and "What can you do?" receive a
real capability overview without a model request. This describes existing
customer-support functions rather than exposing internal implementation.

For logged-in users who supply a project ID, the assistant can summarize
delivery status, HTTP response code, retry count and fixed troubleshooting
hints based on the most recent or selected event. Every lookup is
project-membership scoped. The model does not read raw logs, payloads,
headers, full receiver URLs or raw error strings. Anonymous users are
prompted to sign in and select a project. The assistant cannot infer
another tenant's project or use a chat message as authorization.

Support can suggest destination setup, but chat text cannot mutate accounts.
A separate, explicit user-confirmed form may invoke the existing authorized
destination API and must never send its one-time signing secret into a model
or conversation history. Other sensitive operations remain out of scope.

## Branded support email

Ticket confirmation and escalation messages retain a plain-text body for
compatibility and add escaped HTML branding with the existing Hookstride
mark embedded as a CID PNG. Resend's `content_id` attachment matches the
`cid:` in the HTML; no third-party image host is queried. This change
affects only support-ticket outbox emails, not authentication or MFA mail.
`SUPPORT_EMAIL_FROM` is optional and must be a verified sender in Resend.
Cloudflare Email Routing and Thunderbird continue handling incoming email
and manual replies independently.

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
