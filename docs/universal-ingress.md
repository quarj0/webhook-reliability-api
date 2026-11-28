# Receive once. Deliver to the right applications.

A single Hookstride project can receive signed events from a service
you use and forward them to one or many HTTPS destinations. The sender might
be your own backend, a code-hosting provider, a payment provider, or another
system. The platform is **not** specific to payments.

## The easiest setup (dashboard)

1. Sign in or register at `https://hookstride.com/login` (use the development dashboard for staging tests).
2. In **Destinations**, add the HTTPS endpoint on your application that receives
   webhook POST requests, e.g. `https://myapp.example/webhooks/`.
3. In **Connections**, select the sender and your destination.
   - **Stripe:** leave the signing-secret field blank at first. Click
     **Connect source** to create an **inactive** source and copy its generated
     gateway URL. Register that URL in Stripe's event destinations, select
     events, and reveal Stripe's **`whsec_...` webhook signing secret**.
     Return to Hookstride, expand the source's **Finish setup** form, paste
     the `whsec_...` secret, then click **Save secret & activate**.
   - **Paystack:** prefer the dedicated `whsec_...` webhook signing secret
     for Paystack endpoints with timestamped signatures. Register the generated
     Hookstride source URL in Paystack and save that endpoint's signing secret.
     Legacy endpoints using `X-Paystack-Signature` can instead use the
     `sk_...` API secret key, but it is a full-access credential and should
     only be shared after a deliberate security review.
   - **Custom/GitHub:** configure the documented signing secret and register
     the generated URL with the sender.
   - **Shopify:** where Go-managed ingress is enabled, choose an active default
     destination and enter the Shopify app signing secret. Register the exact
     generated source URL; allow configuration sync before testing. Verification
     uses Base64 HMAC-SHA256 of the raw body in `X-Shopify-Hmac-Sha256`.
     Use `shopify.event` or a wildcard in event rules; do not use a store access token.
4. Once the source is configured and **active**, send a signed test webhook and
   confirm delivery to your destination. Stripe sources without a signing
   secret remain inactive and reject incoming events. The built-in event route forwards all verified
   incoming events to your chosen destination.

**Where credentials belong:** Provider publishable keys belong only in the
customer's frontend where required, provider API secret keys belong to the
customer's backend, and Hookstride's outgoing project API key belongs in the
sending backend. For **Stripe**, its endpoint-scoped `whsec_...` signing
secret is used by the optional Hookstride Stripe source; its `sk_...` API
key is **not** needed there. For **Paystack**, prefer an endpoint-scoped
`whsec_...` secret when timestamped signing is available; only older legacy
signatures require the full-access `sk_...` API key. Each receiving
application stores the independent **Hookstride destination signing secret**
to verify Hookstride's outbound delivery. Other services can integrate through a trusted backend that first verifies
their original webhook and then sends an authenticated event through Hookstride's
outgoing API. A sender you control may also use Custom when it produces the
specified timestamped JSON HMAC signature; Custom is not a substitute for
validating an upstream provider's own webhook.

**No inbound gateway required:** A server can verify provider messages itself,
then submit its own `order.paid` or `verification.completed` event using
`POST /api/v1/events/`. That outgoing workflow requires no provider secrets
inside Hookstride.

Each source gets its own public ingress URL. Copy the exact URL from Connections; Go-managed sources may use a different origin or `/go` prefix. A typical legacy URL is:

```text
https://YOUR_GATEWAY_DOMAIN/ingest/v1/SOURCE_UUID/
```

The receiver sees the existing Hookstride **outbound envelope**, signed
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

First, open **Connections → Connect multiple independent apps securely**
in the dashboard. Select the shared source and Website B's destination,
then generate a **limited registration key**, shown once. Store it on Website
B's **backend**, not in the browser. It can register only Website B's
references and cannot view secrets or edit routes.

```http
POST /ingest/v1/register-reference/
Authorization: Bearer YOUR_WEBSITE_B_REGISTRATION_KEY
Content-Type: application/json

{
  "reference": "ORDER-B-5031"
}
```

The binding automatically uses the source and destination locked to this
registration key. There are no IDs to send and no main project key to share.
Registering the same reference again returns 200; trying to assign that
reference to another destination returns 409. Registration keys expire in
90 days and can be revoked independently.

A later signed inbound event with that reference is sent **only** to Website B.
Unknown references are stored as unmatched and are not broadcast. A field
such as `metadata.app_id` is not enough to establish ownership, even when the
provider signed the event, because callers may control that metadata. The
registration must come from your trusted backend with an API key.

You can call `POST /api/v1/reference-bindings/` from any language or HTTP
client. `examples/python/register_reference.py` is a ready-to-use example.
The binding's source and destination must belong to the same project.

## Different apps, different frameworks, one delivery contract

The gateway is a secure **transport and routing layer**. It never grants
votes, changes seller plans, activates subscriptions or approves identities.
Each application owns those operations in its own transaction.

For example, one external account can send `charge.success` events for a
voting app, a marketplace and an identity platform. The gateway verifies the
sender, selects the registered destination using the trusted event reference,
and delivers the **same standard envelope** with each destination's own
signature:

```json
{
  "id": "GATEWAY_DELIVERY_UUID",
  "type": "charge.success",
  "created_at": "2026-10-30T20:00:00+00:00",
  "data": {
    "event": "charge.success",
    "data": {"reference": "SITE-ORDER-123", "amount": 5000}
  }
}
```

The envelope's `data` contains the **verified upstream JSON payload**.
Do not expect a native upstream provider signature on the forwarded request.
The destination validates the **gateway** signature
(`X-Webhook-Timestamp` and `X-Webhook-Signature: v1=...`) with its own
destination secret.

| Destination | Example route | Business code it executes |
| --- | --- | --- |
| Voting application | `/api/webhooks/reliability/` | Verify payment, credit votes or issue tickets |
| Marketplace | `/api/webhooks/reliability/` | Verify payment, activate a seller plan or promotion |
| Identity platform | `/api/webhooks/reliability/` | Verify payment, grant usage credits or subscription access |

Endpoints can be Django, FastAPI, Next.js, Java, Go or any HTTPS server.
Only the receiving handler is framework-specific. We provide a
[ready-to-adapt Django receiver](../examples/django/views.py) and
[Next.js App Router receiver](../examples/nextjs/app/api/webhooks/route.ts).
They both validate the same signature and envelope, require durable
idempotency and deliberately require the developer to implement business logic.

### Recurring subscriptions, renewals and cancellations

For recurring events, register both any initial transaction reference and a
stable subscription/customer reference if the provider supplies one. A source
can select the signed field that identifies the owning app (for example,
`data.subscription.subscription_code`). Events without a matching trusted
binding are retained as **unrouted**, not broadcast to every site.

A single source currently has one configured `reference_path`. If a
provider delivers unrelated event shapes that use different reference fields,
configure explicit event rules or separate sources where the provider
supports multiple webhook URLs. **Do not rely on an untrusted app name or
user-editable metadata for high-value routing.**

The receiving app must also independently verify state transitions such as
payment settled → entitlement active, renewal → extended expiry, cancelled →
revoked/ending, and failures → grace period. The gateway does not implement
those business transitions.

### Isolation when apps share an upstream account

Each destination has an independent URL and outgoing signing secret. The
shared provider credential belongs only to the gateway. Project API keys are
administrative and **must not be copied into all your apps** just to register
event references: a project-level key could otherwise change another app's
routing. Use one **limited registration key per receiving application**,
scoped to a single source and destination; provision and revoke them in the
dashboard. Never embed any secret key in client-side apps.

## Different applications, different delivery contracts

The gateway never needs to know whether your application is a voting system,
a marketplace, an identity service, a subscription platform, or something else.
It verifies the upstream sender and selects the intended destination. **Your
application remains responsible for its own business rules**, such as counting
a vote, activating a subscription, issuing credits, or reversing an order.

A single source can deliver one verified upstream event to different
applications, and **each destination can independently choose a delivery
contract**. In the dashboard, open **Destinations → Delivery format &
authentication**:

| Format | Receiver gets | Best for |
| --- | --- | --- |
| Standard | `{id, type, created_at, data}` | New applications |
| Original JSON | The stored upstream JSON object | Existing provider-shaped handlers |
| Custom fields | A bounded mapped JSON shape | Existing application-specific APIs |

All delivery modes **retain our `X-Webhook-Id`, `X-Webhook-Event`,
`X-Webhook-Timestamp`, `X-Webhook-Signature` headers**. The signature is
computed over the exact JSON bytes sent, using each destination's own signing
secret. Original JSON means equivalent parsed JSON, **not byte-for-byte
preservation** of the provider's original wire payload. It does not magically
reproduce a provider's native cryptographic signature.

Example custom field mapping for one application:

```json
{
  "transaction.reference": "payload.data.reference",
  "transaction.event": "event.type",
  "owner": {"const": "my-application"}
}
```

The receiver sees a nested object:

```json
{
  "transaction": {
    "reference": "ORDER-123",
    "event": "charge.success"
  },
  "owner": "my-application"
}
```

Source paths are limited to `event.id`, `event.type`,
`event.created_at`, or `payload.some.nested.field`. Output keys can use
dotted names to create nested objects. The mapping allows only scalar
constants, bounded field paths, and **no scripts, template execution,
arbitrary headers, URL expansion, or expression evaluation**. Missing fields
produce JSON `null`.

The optional receiver-auth modes are: signed webhooks only (default),
`Authorization: Bearer <token>` plus the webhook signature, or
`X-Api-Key: <token>` plus the signature. Receiver tokens are encrypted at
rest, shown only when entered, and excluded from API and dashboard reads.
Keep using the per-destination signing secret to verify authenticity even
when bearer/API-key authentication is present.

Configure these through `PUT` or `PATCH` on
`/api/v1/destinations/{id}/delivery/` with a project API key. `GET`
returns safe configuration metadata without exposing credentials.

For reliable retries, **the delivery payload format and field map are
snapshotted at the first send attempt**. Later edits apply to newly sent
events, not the body of an in-flight retry. Credential rotation can affect
future attempts, as expected. A problem at one destination does not block
independently queued deliveries to other destinations. Applications must still
make their webhook handlers idempotent by event ID.

**Compatibility limitation:** this layer does not forward browser callback
redirects, transform signatures to impersonate third-party providers, or
perform business actions. Existing webhooks that insist on a provider-native
HMAC must be updated to verify our distinct destination signature, or use an
adapter controlled by the application owner.

## API endpoints

The dashboard handles the normal setup. Applications wanting automation can
use the project API key on these paths:

```http
GET, PUT, PATCH           /api/v1/destinations/{id}/delivery/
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
GET, POST                 /api/v1/reference-registration-keys/
POST                      /api/v1/reference-registration-keys/{id}/revoke/
POST                      /ingest/v1/register-reference/  (limited key)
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
| Paystack | Timestamped `Paystack-Signature` with `t` / `v1` and `whsec_` (preferred); legacy `X-Paystack-Signature` with an API secret (HMAC-SHA512) |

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
