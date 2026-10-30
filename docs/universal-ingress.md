# Receive once. Deliver to the right applications.

A single Webhook Reliability project can receive signed events from a service
you use and forward them to one or many HTTPS destinations. The sender might
be your own backend, a code-hosting provider, a payment provider, or another
system. The platform is **not** specific to payments.

## The easiest setup (dashboard)

1. Create your workspace at `/app/register/`.
2. In **Destinations**, add the HTTPS endpoint on your application that receives
   webhook POST requests, e.g. `https://myapp.example/webhooks/`.
3. In **Connections**, add a source, select the sender and your destination,
   and enter its signing secret if it has one. Click **Connect source**.
4. Copy the source's generated **gateway URL** and paste it into the sender's
   webhook configuration. The built-in event route forwards all verified
   incoming events to your chosen destination.

Each source gets its own public ingress URL:

```text
https://YOUR_GATEWAY_DOMAIN/ingest/v1/SOURCE_UUID/
```

The receiver sees the existing Webhook Reliability **outbound envelope**, signed
with the destination's own secret. Automatic retries, attempt history and
replay work as they do for events sent directly through the API.

Custom application senders must send the raw UTF-8 JSON body with
`X-Webhook-Timestamp: <current Unix seconds>` and
`X-Webhook-Signature: sha256=<HMAC-SHA256(secret, timestamp + "." + raw_body)>`.
The timestamp must be within five minutes. See
`examples/python/send_inbound.py` and `examples/javascript/send-inbound.mjs`
for complete working examples.

## One sender, multiple websites

Create a project for the shared sender, with one destination for each
website. You can register multiple sources and destinations in the same
project. Destinations do not automatically receive every event unless you add
matching routes.

**By event type** — Add a routing rule for each destination:

| Sender event | Destination |
| --- | --- |
| `order.created` | `https://orders.example/webhooks/` |
| `customer.updated` | `https://crm.example/webhooks/` |
| `booking.*` | `https://booking.example/webhooks/` |

Rules support a type, a trailing `*` wildcard, and an optional exact match on
a dotted JSON field. Multiple rules can deliver the same event to multiple
destinations, subject to `WEBHOOK_MAX_FANOUT`. No code or expressions run.

For a provider-neutral integration, set **Reference field** in advanced source
settings to the signed JSON path containing the reference, for example
`data.reference`, `context.transaction_id`, or `order.id`. Leave it blank
to use the common `data.reference` / `reference` fallback. The gateway
reads only the configured field when one is explicitly selected, so an
unrelated field cannot redirect an event.

**By trusted reference** — Select **Advanced routing → Known reference** when
the sender has one shared account but events belong to different applications.
For example, your backend registers an order reference **before** creating the
order/transaction at the provider:

```http
POST /api/v1/reference-bindings/
Authorization: Bearer YOUR_PROJECT_KEY
Content-Type: application/json

{
  "source": "SOURCE_UUID",
  "endpoint": "WEBSITE_B_DESTINATION_UUID",
  "reference": "ORDER-B-5031"
}
```

A later signed inbound event with that reference is sent **only** to Website B.
Unknown references are stored as unmatched and are not broadcast. A field
such as `metadata.app_id` is not enough to establish ownership, even when the
provider signed the event, because callers may control that metadata. The
registration must come from your trusted backend with an API key.

You can call `POST /api/v1/reference-bindings/` from any language or HTTP
client. `examples/python/register_reference.py` is a ready-to-use example.
The binding's source and destination must belong to the same project.

## API endpoints

The dashboard handles the normal setup. Applications wanting automation can
use the project API key on these paths:

```http
GET, POST                 /api/v1/sources/
GET, PATCH               /api/v1/sources/{id}/
POST                     /api/v1/sources/{id}/rotate-secret/
GET, POST                 /api/v1/routes/
GET, PATCH, DELETE       /api/v1/routes/{id}/
GET, POST                 /api/v1/reference-bindings/
GET, DELETE              /api/v1/reference-bindings/{id}/
GET                       /api/v1/inbound-events/
GET                       /api/v1/inbound-events/{id}/
POST                      /api/v1/inbound-events/{id}/redispatch/
GET                       /api/v1/ingress-stats/
```

New and exact duplicate events receive HTTP 200. An external ID reused with
a **different** signed body receives HTTP 409. Unverified requests receive
HTTP 401; oversized bodies receive 413. Distinct upstream events count once
against a project's event quota regardless of number of destinations; their
outbound deliveries are tracked individually.

## Provider signatures

| Sender | Signature verification |
| --- | --- |
| Custom | HMAC-SHA256 of timestamp + "." + raw body (5-minute window) |
| GitHub | `X-Hub-Signature-256`, HMAC-SHA256 of raw body |
| Stripe | `Stripe-Signature`, timestamp-bound HMAC-SHA256 (5-minute window) |
| Paystack | `x-paystack-signature`, HMAC-SHA512 of raw body |

For other senders, add an explicit verifier for their documented authentication
scheme. The current source options deliberately **do not** provide an insecure
"accept unsigned requests" mode. Unsupported providers are not silently
treated as trusted custom senders.

GitHub's unsigned event-type header cannot control delivery rules. GitHub
events receive the stable type `github.event` so routes can use signed
body fields such as `action`. Paystack events use the signed `event` field.
Custom and Stripe event types are parsed from the signed JSON body.

## Security and production prerequisites

Inbound is disabled by default. Do not set `WEBHOOK_INGRESS_ENABLED=1` until
the migration, tests, outbound egress filtering and review have passed.

- `WEBHOOK_INGRESS_ENCRYPTION_KEY` must be a **URL-safe base64 encoding of
  exactly 32 random bytes**, stored only in Coolify secrets. Generate locally:
  `python -c "import base64,secrets;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"`
  AES-256-GCM encrypts provider credentials and binds ciphertext to the
  specific source ID. Losing this key makes stored credentials unrecoverable;
  protect and back it up separately, and plan rotation/KMS for scale.
- In production a **real, network-enforced egress filtering proxy** is
  required as `WEBHOOK_EGRESS_PROXY`. It must deny private/loopback/link-local
  IPs, cloud metadata hosts and all non-HTTPS destinations, including after
  DNS resolution, across IPv4 and IPv6. The application refuses production
  activation without a configured proxy, but **the proxy's policy must still
  be tested**. Do not enter an unfiltered proxy URL.
- Ingress requires signing; custom senders include a fresh timestamp.
  Signatures are checked against raw bytes using constant-time comparison.
- Every distinct source/event ID gets a durable replay receipt, separate from
  full payloads. Payloads are pruned after `WEBHOOK_EVENT_RETENTION_DAYS`
  (default 30). Receipts are kept longer
  (`WEBHOOK_INGRESS_RECEIPT_RETENTION_DAYS`, default 365).
  Events arriving after the receipt retention window may be accepted again.
- Default `WEBHOOK_MAX_FANOUT=25`, per-source+IP throttles, a global IP rate
  limit and a 256 KiB body limit protect the first release. Deploy ingress
  behind an edge provider offering WAF and DDoS protection.
- Incoming webhook signature verification establishes **sender authenticity**,
  not payment validity, user ownership or any other business rule. Receiving
  applications must independently verify relevant business facts.
- The gateway is at-least-once delivery, not guaranteed exactly-once; handlers
  must be idempotent. For high-risk data, prefer event IDs and authenticated
  retrieval over sending full sensitive records.

## Validation

Run locally with Python 3.14.6 and `uv`:

```bash
uv lock --check
uv sync --frozen --all-groups
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run ruff check .
uv run pytest
```

Then run staging signed-webhook tests for duplicate, timeout, replay,
cross-tenant routing and external receiver failures. Use an independent security
review before enabling the gateway for external customers.
