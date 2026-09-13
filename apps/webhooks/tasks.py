import hashlib
import hmac
import json
import math
import time
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx
from celery import shared_task
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import DeliveryAttempt, Event
from .security import validate_public_webhook_url
from .usage import record_delivery_attempt, record_terminal_event

RETRYABLE_STATUS_CODES = {408, 409, 425, 429}
MAX_RETRY_AFTER_SECONDS = 24 * 60 * 60


def _backoff_seconds(attempt_number: int) -> int:
    schedule = [30, 120, 600, 3600, 21600]
    index = min(max(attempt_number - 1, 0), len(schedule) - 1)
    return schedule[index]


def _is_retryable_status(status_code: int) -> bool:
    return status_code in RETRYABLE_STATUS_CODES or 500 <= status_code < 600


def _retry_after_seconds(response: httpx.Response) -> int | None:
    value = response.headers.get("Retry-After")
    if not value:
        return None

    try:
        seconds = int(value)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=UTC)
        seconds = math.ceil((retry_at - datetime.now(UTC)).total_seconds())

    if seconds <= 0:
        return 1
    return min(seconds, MAX_RETRY_AFTER_SECONDS)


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


@shared_task(bind=True, max_retries=None)
def deliver_event(self, event_id: str) -> None:
    countdown = None

    # Keep the event row locked through the outbound request. This prevents two
    # workers from normally delivering the same event concurrently. A receiver
    # must still deduplicate by X-Webhook-Id because at-least-once delivery can
    # duplicate a request if a worker dies after the remote server accepts it.
    with transaction.atomic():
        event = (
            Event.objects.select_for_update()
            .select_related("endpoint")
            .get(id=event_id)
        )
        if event.status in {Event.Status.DELIVERED, Event.Status.FAILED}:
            return
        if not event.endpoint.is_active:
            event.status = Event.Status.FAILED
            event.last_error = "Endpoint is disabled."
            event.next_attempt_at = None
            event.save(update_fields=["status", "last_error", "next_attempt_at"])
            record_terminal_event(event.endpoint.project_id, delivered=False)
            return

        attempt_number = event.attempt_count + 1
        max_attempts = settings.WEBHOOK_MAX_ATTEMPTS
        body = _event_body(event)
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "WebhookReliability/0.2",
            "X-Webhook-Id": str(event.id),
            "X-Webhook-Event": event.event_type,
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Signature": _signature(
                event.endpoint.signing_secret,
                timestamp,
                body,
            ),
        }

        event.status = Event.Status.DELIVERING
        event.save(update_fields=["status"])

        started = time.monotonic()
        status_code = None
        response_body = ""
        error = ""
        retryable = True
        retry_after = None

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
                retryable = _is_retryable_status(response.status_code)
                if retryable:
                    retry_after = _retry_after_seconds(response)
        except ValidationError as exc:
            error = "; ".join(exc.messages)
            retryable = False
        except httpx.HTTPError as exc:
            error = str(exc)
            retryable = True

        duration_ms = max(0, int((time.monotonic() - started) * 1000))
        succeeded = status_code is not None and 200 <= status_code < 300

        DeliveryAttempt.objects.create(
            event=event,
            attempt_number=attempt_number,
            status_code=status_code,
            duration_ms=duration_ms,
            response_body=response_body,
            error=error,
        )
        record_delivery_attempt(event.endpoint.project_id)
        event.attempt_count = attempt_number

        if succeeded:
            event.status = Event.Status.DELIVERED
            event.delivered_at = timezone.now()
            event.last_error = ""
            event.next_attempt_at = None
            event.save(
                update_fields=[
                    "status",
                    "delivered_at",
                    "last_error",
                    "next_attempt_at",
                    "attempt_count",
                ]
            )
            record_terminal_event(event.endpoint.project_id, delivered=True)
            return

        event.last_error = error or "Webhook delivery failed."
        if not retryable or attempt_number >= max_attempts:
            event.status = Event.Status.FAILED
            event.next_attempt_at = None
            event.save(
                update_fields=["status", "last_error", "next_attempt_at", "attempt_count"]
            )
            record_terminal_event(event.endpoint.project_id, delivered=False)
            return

        countdown = retry_after or _backoff_seconds(attempt_number)
        event.status = Event.Status.PENDING
        event.next_attempt_at = timezone.now() + timedelta(seconds=countdown)
        event.save(
            update_fields=["status", "last_error", "next_attempt_at", "attempt_count"]
        )

    raise self.retry(countdown=countdown)
