"""FastAPI receiving endpoint for Hookstride outbound deliveries.

Install FastAPI in your application and register this router or copy the route.
This example supports standard Hookstride JSON envelopes only.
Set WEBHOOK_DESTINATION_SECRET on the server, never in client code.
Implement apply_business_event() with an atomic UNIQUE event ID receipt and the
business operation in the same transaction before returning HTTP 200.
"""

import hashlib
import hmac
import json
import os
import time
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request

router = APIRouter()


async def apply_business_event(event_id: UUID, event_type: str, data: dict) -> None:
    """Record event_id idempotently and apply business changes transactionally."""
    raise NotImplementedError("Implement durable idempotent processing first.")


@router.post("/webhooks/hookstride")
async def receive_hookstride(request: Request):
    secret = os.environ.get("WEBHOOK_DESTINATION_SECRET")
    if not secret:
        raise HTTPException(status_code=503, detail="Receiver not configured")

    timestamp = request.headers.get("x-webhook-timestamp", "")
    signature = request.headers.get("x-webhook-signature", "")
    if not timestamp.isascii() or not timestamp.isdecimal():
        raise HTTPException(status_code=401, detail="Invalid signature")
    if abs(time.time() - int(timestamp)) > 300:
        raise HTTPException(status_code=401, detail="Invalid signature")

    body = await request.body()
    if len(body) > 262_144:
        raise HTTPException(status_code=413, detail="Payload too large")
    expected = "v1=" + hmac.new(
        secret.encode("utf-8"),
        timestamp.encode("ascii") + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        message = json.loads(body)
        event_id = UUID(message["id"])
        event_type = message["type"]
        data = message["data"]
        if not isinstance(event_type, str) or not isinstance(data, dict):
            raise ValueError("Malformed event")
        # Check unsigned delivery metadata against fields from the signed body.
        if (
            str(event_id) != request.headers.get("x-webhook-id", "")
            or event_type != request.headers.get("x-webhook-event", "")
        ):
            raise ValueError("Header does not match signed event")
    except (KeyError, TypeError, ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Malformed event") from None

    # A failed application transaction must NOT be acknowledged as delivered.
    # The receiver should store the event ID and business changes atomically.
    try:
        await apply_business_event(event_id, event_type, data)
    except Exception:
        raise HTTPException(status_code=503, detail="Processing failed") from None
    return {"received": True}
