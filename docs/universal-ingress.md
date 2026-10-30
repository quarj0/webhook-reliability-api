# Universal inbound webhook gateway (v1)

The Webhook Reliability API is **provider-agnostic infrastructure**. A developer
can receive external notifications on one URL, verify them, and safely forward
them to one or many of their endpoints. Each forwarded event uses the existing
Celery/Redis delivery engine, signed outbound requests, durable retries,
attempt history, idempotency, replay, usage metering and project isolation.

**No hardcoded VoteEasy, Lodvex, Idovra or marketplace business logic.** These
applications are merely examples of destination endpoints, not privileged users.

## Architecture

```text
Paystack / Stripe / GitHub / custom source
                 |
                 | POST /ingest/v1/<source_uuid>/
                 v
     Provider-specific raw HMAC signature verification
                 |
                 v
     Deduplicated IncomingMessage in PostgreSQL
                 |
                 +--- rules: event type + optional dotted JSON field match
                 |
                 +--- reference: authenticated pre-registered reference -> endpoint
                 |
                 v
     Distinct project-owned destination endpoints
                 |
                 v
     Existing Event + IncomingDelivery records (atomic)
                 |
                 v
     Celery delivery engine (HMAC, retries, logs, replay)
```

An upstream webhook is acknowledged only after database commit. Initial broker
publish failures are recovered by the existing Celery Beat reconciler.
One verified incoming event is metered **once**, even if it fans out to more
than one endpoint. Every outbound attempt is still metered separately.

## Getting started (Postman-friendly)

Authenticate to `/control/v1/auth/register/` or `/control/v1/auth/login/`,
then issue a **project** key using
`/control/v1/projects/<project_uuid>/api-keys/`. The following endpoints
use the key, not the control-plane token:

```http
Authorization: Bearer whrk_...
```

### 1. Create destination endpoints

```http
POST /api/v1/endpoints/
Content-Type: application/json

{"name":"Booking service","url":"https://example.com/hooks/bookings"}
```

Create as many as necessary for the project. The create response returns the
outgoing `signing_secret` once; store it securely at the destination.

### 2. Register a source

Generic custom application:

```http
POST /api/v1/sources/
Authorization: Bearer whrk_...
Content-Type: application/json

{"name":"Custom application","provider":"custom","routing":"rules"}
```

Response has an `id`, an `ingest_url` and a generated one-time
`signing_secret` for **custom** sources. This is the HMAC shared secret the
sender must use. Normal GET responses do not expose secrets.

Configured external provider, for example one Paystack account:

```http
POST /api/v1/sources/
Authorization: Bearer whrk_...
Content-Type: application/json

{
  "name":"Shared Paystack account",
  "provider":"paystack",
  "routing":"reference",
  "signing_secret":"YOUR_PAYSTACK_SECRET_KEY"
}
```

Provider-specific secrets are **never returned** in the API response. The
secret is currently stored in the service database and must be protected with
strict database access controls and encrypted backups. **Application-level
secret encryption/KMS integration is a production security requirement before
offering third-party customers credential storage at scale.** Never commit
provider secrets to Git or paste them into support chats.

Supported initial verifier adapters:

| Provider | Incoming signature |
| --- | --- |
| `custom` | `X-Webhook-Signature: sha256=<hex HMAC-SHA256(raw body)>` |
| `paystack` | `x-paystack-signature: <hex HMAC-SHA512(raw body)>` using merchant secret |
| `github` | `X-Hub-Signature-256: sha256=<hex HMAC-SHA256(raw body)>` |
| `stripe` | `Stripe-Signature: t=...,v1=...` HMAC-SHA256 over timestamp and raw body with a five-minute tolerance |

All inputs must be JSON objects and are limited by
`WEBHOOK_MAX_PAYLOAD_BYTES` (default 256 KiB).
Ingress throughput is throttled by `WEBHOOK_INGEST_RATE` (default
`1000/min`) using a shared Redis cache in production.

### 3a. Register event subscriptions

For a source created with `routing: "rules"`:

```http
POST /api/v1/routes/
Authorization: Bearer whrk_...
Content-Type: application/json

{
  "source":"SOURCE_UUID",
  "endpoint":"ENDPOINT_UUID",
  "event_pattern":"booking.*",
  "match_path":"data.status",
  "match_value":"confirmed"
}
```

- `event_pattern` can be an exact event type, `booking.*`, or `*`.
- `match_path` and `match_value` can be omitted for event-type-only routing.
- Routes are always scoped to their source's project; duplicate matching rules
  are deduplicated to one delivery per endpoint.
- The JSON match is an **exact string match**. Only dotted object keys are
  supported; no arbitrary expressions or executable filters.

### 3b. Register trusted reference bindings (shared Paystack account)

For `routing: "reference"`, an authenticated application registers the
transaction reference **before** it initiates a provider transaction:

```http
POST /api/v1/reference-bindings/
Authorization: Bearer whrk_...
Content-Type: application/json

{
  "source":"SHARED_PAYSTACK_SOURCE_UUID",
  "endpoint":"VOTEEASY_DESTINATION_UUID",
  "reference":"VE-ORDER-1024"
}
```

A second application could register `LDV-BOOKING-2045` with its own
destination. A given reference can belong to exactly one endpoint per source.

Configure the provider dashboard to send to the source's unique URL:

```text
https://your-webhooks-domain.example/ingest/v1/SOURCE_UUID/
```

The gateway checks the provider HMAC first, reads `data.reference`, finds the
previously registered binding, and only then forwards the verified event.
A provider-supplied `metadata.app_id` **does not override** the binding.
Unknown references are persisted as **unrouted** (zero deliveries); they are
not guessed and not broadcast to other applications.

For shared-payment-account integrations, ensure that only trusted backend
services can register references, and prevent unauthorized applications from
accessing each other's project keys. Use a dedicated central tenant/project
for the shared source. Verify amounts, currencies, transaction ownership and
business state in the receiving application; the gateway validates webhook
origin and routing, **not the business correctness of a payment**.

### 4. Send a custom event

Let `BODY` be the **exact raw JSON request body bytes**. Sign with
HMAC-SHA256 using the shared secret. Example Python:

```python
import hashlib
import hmac
import json
import urllib.request

secret = "CUSTOM_SOURCE_SIGNING_SECRET"
source_id = "SOURCE_UUID"
body = json.dumps(
    {"id": "evt-0001", "type": "booking.confirmed", "data": {"status": "confirmed"}},
    separators=(",", ":"),
).encode("utf-8")
signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

request = urllib.request.Request(
    f"https://your-webhooks-domain.example/ingest/v1/{source_id}/",
    data=body,
    headers={
        "Content-Type": "application/json",
        "X-Webhook-Signature": f"sha256={signature}",
        "X-Webhook-Id": "evt-0001",
    },
    method="POST",
)
with urllib.request.urlopen(request, timeout=20) as response:
    print(response.status, response.read())
```

New and duplicate deliveries both return HTTP **200** (compatible with
Paystack webhook acknowledgment expectations). The JSON response includes
`id`, `event_type`, `routed`, and `duplicate`. A repeated event ID with
different signed body returns HTTP 409. Unauthenticated or tampered requests
return HTTP 401, over-quota requests 429, and oversized bodies 413.

### 5. Inspect, replay and manage

```http
GET    /api/v1/sources/
GET    /api/v1/sources/<uuid>/
PATCH  /api/v1/sources/<uuid>/
POST   /api/v1/sources/<uuid>/rotate-secret/

GET    /api/v1/routes/
POST   /api/v1/routes/
PATCH  /api/v1/routes/<uuid>/
DELETE /api/v1/routes/<uuid>/

GET    /api/v1/reference-bindings/
POST   /api/v1/reference-bindings/
DELETE /api/v1/reference-bindings/<uuid>/

GET    /api/v1/ingress-stats/
GET    /api/v1/inbound-events/
GET    /api/v1/inbound-events/<uuid>/
POST   /api/v1/inbound-events/<uuid>/redispatch/

GET    /api/v1/events/
GET    /api/v1/events/<uuid>/
POST   /api/v1/events/<uuid>/replay/
```

`redispatch` is useful after adding a missing rule/binding: it delivers
only to newly matching endpoints, so repeated redrives do not create extra
deliveries for an existing destination. Terminal delivery replay remains
available through the original outgoing `events/{uuid}/replay/` endpoint.

The `ingress-stats/` endpoint provides project-level source totals, received
and unrouted counts, and downstream delivery status counts.

An event with no matching route is accepted and persisted, counted as one
ingested upstream event, but forwarded nowhere. You can inspect and
redispatch it after fixing the routing configuration.

## Retention and safety

- The existing daily terminal-event pruning removes delivery history older
  than `WEBHOOK_EVENT_RETENTION_DAYS` (default 30 days). This now also runs
  `prune_inbound_messages` to erase expired upstream payload records after
  their linked delivery records have been pruned. Pending and in-flight
  deliveries are not removed.
- Provider IDs are deduplicated for as long as the underlying incoming record
  is retained. Long-lived replay/tombstone suppression past the payload
  retention period is a future hardening requirement.
- The current implementation verifies signatures, not the logical veracity of
  events. Downstream services must still validate business rules.
- Provider secrets are currently stored in the database (not exposed by API
  reads), and the existing outbound SSRF check remains DNS-level. A KMS-backed
  credential vault and enforced network-level egress restrictions are required
  before a broad public production rollout.
- Do not route high-risk identity or medical data to arbitrary destinations.
  Prefer event identifiers, status changes and authenticated resource fetching.
- `WEBHOOK_MAX_FANOUT` defaults to 25 destinations per upstream event.
- The inbound feature includes API-first management, not a hosted billing
  checkout or completed customer dashboard. Those remain separate deliverables.

## Verification

```bash
bash scripts/validate-local.sh
```

Then verify via a staging deployment and signed end-to-end deliveries, including
concurrent retries, duplicate IDs, timeout behavior, and cross-project isolation.
Do not merge or launch publicly before the test suite, Docker build, migration
check, and staging security review have passed.
