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
- The Coolify development and staging manifests default the customer inbox to on;
  no operator setting is required. New inbox tickets still require a signed-in
  customer and an explicit per-ticket opt-in using inbox protocol version 1.
  Older clients can continue to submit email-only tickets. An explicit
  `SUPPORT_HUMAN_INBOX_ENABLED=0` remains a rollback override. Existing inbox tickets stay
  readable after disabling new opt-ins. Staff replies are sent in full by email
  whether or not the ticket also appears in the inbox.
- `SUPPORT_NOTIFICATION_EMAIL`: inbox for human escalations; defaults to the
  existing `HOOKSTRIDE_SUPPORT_EMAIL`.
- `SUPPORT_EMAIL_FROM`: optional sender for branded support-ticket emails,
  for example `Hookstride Support <support@hookstride.com>`. This address
  must be verified with Resend. The fallback is `AUTH_EMAIL_FROM`.
  Verification-code emails keep their existing sender and implementation.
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

## Read-only assistance and human support

The assistant's capabilities introduction and destination-creation guidance
are deterministic answers and do not consume model tokens. For authenticated
project members, a request to debug a recent or selected webhook delivery
returns a fixed explanation based only on event status, attempt count and
safe HTTP status/transport categories. Raw logs, payloads, headers and arbitrary
stored error strings are never sent to the model or customer-facing response.
A visitor without an authorized project receives sign-in guidance.

Support chat provides product guidance and authorized read-only diagnostics.
Its interactive actions are project selection, ticket submission and human
support conversation/replies. Account changes stay in the dashboard or
authorized developer tools. The existing authenticated action APIs are also
used by CLI and ordinary dashboard components; retain their role, scoping and
confirmation checks. They are not tools available to the assistant.
Preserve durable human threads, optional transcript attachment, private notes,
unread status and staff replies. Ticket submission requires customer approval.

## Branded support emails

Support outbox notifications include escaped HTML with the existing Hookstride
mark embedded as a PNG using Resend's CID attachments, plus the original
plain-text body. This applies to support tickets and staff responses only;
authentication, invitation, and MFA emails are unchanged. Thunderbird's manual
signature is configured separately.

## API

- `POST /control/v1/support/ai/`: stream responses as server-sent events.
- `GET /control/v1/support/ai/?conversation=<signed-token>`: conversation history.
- `POST /control/v1/support/feedback/`: mark a response useful/not useful.
- `POST /control/v1/support/tickets/`: create a durable support ticket.
- `GET /control/v1/support/admin/tickets/`: staff-only queue.
- `GET/POST /control/v1/support/admin/tickets/<uuid>/`: staff review, internal
  notes, replies and status updates.
- The existing `POST /control/v1/support/contact/` remains available.

## Review customer tickets

Open the **Support inbox** in the staff dashboard. Ops links to the same inbox.
Use **Open staff support inbox** in an escalation email, then find the
ticket using the `HS-` reference in the message. The inbox requires staff
authentication.

**Conversation context** shows the attached Support chat, if one exists.
Tickets submitted without a chat and chats deleted by their owner have no
transcript. Staff can add an internal note, reply to the customer or update
the ticket status from the same screen.

## Release checks

Run `uv run python manage.py makemigrations --check --dry-run`,
`uv run python manage.py check`, `uv run pytest tests/test_support_system.py`,
and the full backend test suite. Test the frontend typecheck, Vinext build, and
mobile/desktop UI.

Verify production-like Redis rate limiting, correct authentication, private
project isolation, model failures, failed Resend calls, Celery retries, help
escalations, and staff authorization. Do not merge to main before real
backend-dev/frontend-dev integration testing and security review.

## Confirmed user actions (development)

Support reuses the dashboard's existing typed business handlers for project
creation/name/slug changes, payload-format changes, reference registration,
delivery replay, team invitations/member changes and failure-alert controls.
Synthetic test delivery uses the existing quota service and delivery worker;
no recoverable project API key is required. Existing destination credentials
are used internally by the worker and never enter model context or chat.

The server advertises role- and feature-scoped capabilities. Every mutation
requires a five-minute, single-use approval bound to the user, action, payload
digest and project. First-project creation uses a null project scope with the
workspace ID bound inside the payload and freshly authorized on confirmation.
Previews never dispatch events, send invitation/alert emails or consume quota.
Confirmation rechecks membership, role, resource ownership and stale values.
Existing handler-specific restrictions (owner/admin boundaries, duplicate
references, verified alert recipient and resend/test throttles) remain in force.

No generic URL, method or model-supplied API request can execute. Billing and
key operations are absent from the action registry. Billing reads use the
current effective intake allowance, including expired Team access and active
Flex credits; payment history remains owner-only. Ownership transfer, MFA and
credential changes remain in protected self-service flows. Sending a test or
replay is a normal metered delivery action, not a billing-management permission.
The optional incoming flag gates incoming actions only; outgoing destinations
and delivery tests remain available when the incoming gateway is disabled.
# Customer history deletion

`DELETE /control/v1/support/ai/` accepts either a signed `conversation` token
or `clear_history: true`, plus an optional `project_id`. A single deletion
rechecks ownership and readable project scope. Clearing saved history requires
authentication and deletes only the caller's conversations in the selected
project; no project selected means only their unscoped conversations.

Messages are removed with their conversation. Linked human-support tickets are
retained with their conversation reference cleared; business resources and
action audit records are unchanged. Deletion also works when the AI service is
not configured. The browser requires confirmation, invalidates pending restores,
and clears its active token when that conversation is removed. The frontend
proxy validates same-origin JSON deletion requests and never chooses an API path
from customer input.
