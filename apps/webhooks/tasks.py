import hashlib
import hmac
import json
import time
from datetime import timedelta

import httpx
from celery import shared_task
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import DeliveryAttempt, Event
from .security import validate_public_webhook_url


def _backoff_seconds(attempt_number: int) -> int:
    schedule = [30, 120, 600, 3600, 21600]
    index = min(max(attempt_number - 1, 0), len(schedule) - 1)
    return schedule[index]


def _event_body(event: Event) -> bytes:
    envelope = {
        "id": str(event.id),
        "type": event.event_type,
        "created_at": event.created_at.isoformat(),
        "data": event.payload,
    }
    return json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode()


def _signature(secret: str, timestamp: str, body: bytes) -> str:
    signed_payload = timestamp.encode() + b"." + body
    digest = hmac.new(secret.encode(), signed_payload, hashlib.sha256).hexdigest()
    return f"v1={digest}"


@shared_task(bind=True)
def deliver_event(self, event_id: str) -> None:
    event = Event.objects.select_related("endpoint").get(id=event_id)
    if event.status in {Event.Status.DELIVERED, Event.Status.FAILED}:
        return
    if not event.endpoint.is_active:
        Event.objects.filter(id=event.id).update(
            status=Event.Status.FAILED,
            last_error="Endpoint is disabled.",
            next_attempt_at=None,
        )
        return

    attempt_number = event.attempt_count + 1
    max_attempts = settings.WEBHOOK_MAX_ATTEMPTS
    body = _event_body(event)
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "WebhookReliability/0.1",
        "X-Webhook-Id": str(event.id),
        "X-Webhook-Event": event.event_type,
        "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Signature": _signature(event.endpoint.signing_secret, timestamp, body),
    }

    Event.objects.filter(id=event.id).update(status=Event.Status.DELIVERING)
    started = time.monotonic()
    status_code = None
    response_body = ""
    error = ""

    try:
        validate_public_webhook_url(event.endpoint.url)
        response = httpx.post(
            event.endpoint.url,
            content=body,
            headers=headers,
            timeout=settings.WEBHOOK_REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,
        )
        status_code = response.status_code
        response_body = response.text[:4000]
        if not 200 <= response.status_code < 300:
            error = f"Destination returned HTTP {response.status_code}."
    except (httpx.HTTPError, ValidationError) as exc:
        error = str(exc)

    duration_ms = max(0, int((time.monotonic() - started) * 1000))
    succeeded = status_code is not None and 200 <= status_code < 300

    with transaction.atomic():
        locked_event = Event.objects.select_for_update().get(id=event.id)
        DeliveryAttempt.objects.create(
            event=locked_event,
            attempt_number=attempt_number,
            status_code=status_code,
            duration_ms=duration_ms,
            response_body=response_body,
            error=error,
        )
        locked_event.attempt_count = attempt_number

        if succeeded:
            locked_event.status = Event.Status.DELIVERED
            locked_event.delivered_at = timezone.now()
            locked_event.last_error = ""
            locked_event.next_attempt_at = None
            locked_event.save(
                update_fields=[
                    "status",
                    "delivered_at",
                    "last_error",
                    "next_attempt_at",
                    "attempt_count",
                ]
            )
            return

        locked_event.last_error = error or "Webhook delivery failed."
        if attempt_number >= max_attempts:
            locked_event.status = Event.Status.FAILED
            locked_event.next_attempt_at = None
            locked_event.save(
                update_fields=["status", "last_error", "next_attempt_at", "attempt_count"]
            )
            return

        countdown = _backoff_seconds(attempt_number)
        locked_event.status = Event.Status.PENDING
        locked_event.next_attempt_at = timezone.now() + timedelta(seconds=countdown)
        locked_event.save(
            update_fields=["status", "last_error", "next_attempt_at", "attempt_count"]
        )

    raise self.retry(countdown=countdown, max_retries=max_attempts - 1)
