"""Django/DRF-compatible webhook receiver; no extra SDK required.

Connect this view to a dedicated URL in your app. Set WEBHOOK_DESTINATION_SECRET
to the *destination* signing secret (not the upstream provider secret).
Implement apply_business_event with your application's actual business logic.
This receiver expects the standard Hookstride JSON envelope, not custom/raw formats.
"""

import hashlib
import hmac
import json
import os
import time
import uuid

from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import ReceivedWebhook


def apply_business_event(event_type: str, data: dict) -> None:
    """Implement and commit your application's business operation."""
    raise NotImplementedError(
        "Implement app-specific event handling before going live."
    )


@csrf_exempt  # This endpoint authenticates each request with HMAC instead of CSRF.
@require_POST
def receive_webhook(request):
    raw = request.body
    timestamp = request.headers.get("X-Webhook-Timestamp", "")
    supplied = request.headers.get("X-Webhook-Signature", "")
    secret = os.environ["WEBHOOK_DESTINATION_SECRET"].encode("utf-8")

    try:
        seconds = int(timestamp) if timestamp.isascii() and timestamp.isdecimal() else 0
    except (AttributeError, TypeError, ValueError):
        seconds = 0
    if abs(time.time() - seconds) > 300:
        return HttpResponse(status=401)

    expected = (
        "v1="
        + hmac.new(
            secret, timestamp.encode("ascii") + b"." + raw, hashlib.sha256
        ).hexdigest()
    )
    if not hmac.compare_digest(expected, supplied):
        return HttpResponse(status=401)

    try:
        event = json.loads(raw)
        event_id = uuid.UUID(event["id"])
        event_type = event["type"]
        data = event["data"]
        if not isinstance(event_type, str) or not isinstance(data, dict):
            return HttpResponse(status=400)
        # Headers are unsigned metadata. Bind them to the verified body ID/type.
        if (
            str(event_id) != request.headers.get("X-Webhook-Id", "")
            or event_type != request.headers.get("X-Webhook-Event", "")
        ):
            return HttpResponse(status=400)
    except (KeyError, TypeError, ValueError):
        return HttpResponse(status=400)

    # Durable receipt and business transaction are committed together.
    # If business processing fails, the transaction rolls back and the
    # gateway retries without losing the event.
    with transaction.atomic():
        _, created = ReceivedWebhook.objects.get_or_create(
            event_id=event_id, defaults={"event_type": event_type}
        )
        if created:
            apply_business_event(event_type, data)

    return JsonResponse({"received": True})
