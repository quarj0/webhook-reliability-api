# Outbound fan-out

The normal `POST /api/v1/events/` API continues to send one event to one
destination. Applications that need to notify several receivers with the same
business event—or different events for each destination—can use the
additive endpoint below.

## Request

```http
POST /api/v1/events/fanout/
Authorization: Bearer <project API key>
Idempotency-Key: booking-BK-1042-notify-v1
Content-Type: application/json

{
  "endpoints": ["DESTINATION_UUID_1", "DESTINATION_UUID_2"],
  "event_type": "booking.confirmed",
  "payload": {"booking_id": "BK-1042"}
}
```

For **different purposes per destination**, use `deliveries` instead of
`endpoints` / `event_type` / `payload`:

```json
{
  "deliveries": [
    {
      "endpoint": "DESTINATION_UUID_1",
      "event_type": "booking.confirmed",
      "payload": {"booking_id": "BK-1042"}
    },
    {
      "endpoint": "DESTINATION_UUID_2",
      "event_type": "device.alert",
      "payload": {"device_id": "AL-100"}
    }
  ]
}
```

These are **two different events**, not two values for one `event_type`.
The destinations may use the **same receiving URL** as long as their
destination UUIDs are different. Each receives an independently signed,
retriable event that the receiver can distinguish by its event type. The
shared-event syntax above continues to work unchanged; do not mix the
two request shapes. Each destination has its **own signing secret**, even if
the URL is identical. The `X-Webhook-Destination` request header identifies
the destination UUID so a shared receiver can select the correct secret,
then **verify the signature** before trusting that header or event type.
Never disable signature checking. A change in any destination, event type or payload
with the same `Idempotency-Key` is a conflict.

The API key must belong to the project owning **every** destination.
At least two distinct, active destinations are required. The maximum number
is `WEBHOOK_MAX_FANOUT` (normally 25). A missing, inactive, duplicate or
cross-project destination rejects the **entire** request; no partial routing.

A successful first submission returns HTTP 201 with `duplicate: false`,
`routed` and an `events` array containing each destination ID, event UUID, event type
and initial delivery status. Retries with the same key, recipients and data
return HTTP 200 with `duplicate: true` and the original event IDs, even if
their delivery status has since changed. Reusing a key with any changed
destination set, type or payload returns HTTP 409.

## Delivery and usage

Each receiver gets its **own ordinary Event** with its own ID, signature,
retry schedule and delivery history. A failure at one does not prevent the
other from retrying. Receivers must be idempotent and verify the Hookstride
signature. A reused idempotency key does not create or meter another event.

**Usage is charged as one accepted event per destination**, reusing the
existing per-Event quota and Flex-credit mechanism. Thus two destinations
consume two existing event units. The whole operation is transactional: if
there are insufficient units for every recipient, nothing is accepted or
charged. This differs from incoming source fan-out, which meters one distinct
upstream notification. Projects in the same workspace draw from one allowance.

The idempotency key is required for this endpoint, hashed before it is
stored, and kept in a separate namespace from single-destination event keys.
Compact receipts retain the original event IDs for 365 days after terminal
delivery logs are pruned by default. Retries within that window return the
original IDs without creating deliveries or spending more allowance.

## Safety and staging

- Use a dedicated development project and owned HTTPS receivers.
- Check `GET /api/v1/events/{id}/` for each returned event ID.
- Exercise duplicates, quota rejection, one failed receiver, and independent
  retry recovery before any production promotion.
- Do not use this endpoint to make unverified upstream payments or identity
  notifications authoritative; your backend must authenticate the upstream
  business action before submitting an event.
- The implementation is included in the repository's `main` branch. Confirm
  the deployed API version and complete staging acceptance before using it
  with production receivers.
