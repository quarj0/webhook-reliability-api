import hashlib
import hmac
import logging
import math
import time
import uuid
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx
from celery import shared_task
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import DatabaseError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.alerts import django_recovery_observations
from apps.ingress.delivery_contracts import InvalidDeliveryContract, render_body
from apps.ingress.models import EndpointDeliveryContract, EventDeliverySnapshot

from .log_redaction import safe_body, safe_headers, safe_text, safe_url
from .models import DeliveryAttempt, Event
from .payloads import validate_event_type
from .security import validate_public_webhook_url
from .usage import record_delivery_attempt, record_terminal_event

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = {408, 409, 425, 429}
MAX_RETRY_AFTER_SECONDS = 24 * 60 * 60


def _backoff_seconds(attempt_number: int) -> int:
    schedule = [30, 120, 600, 3600, 21600]
    index = min(max(attempt_number - 1, 0), len(schedule) - 1)
    return schedule[index]


def _delivery_lease_seconds() -> int:
    minimum = math.ceil(settings.WEBHOOK_REQUEST_TIMEOUT_SECONDS) + 15
    return max(settings.WEBHOOK_DELIVERY_LEASE_SECONDS, minimum)


def _seconds_until(value: datetime, now: datetime) -> int:
    return max(1, math.ceil((value - now).total_seconds()))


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
        except TypeError, ValueError, OverflowError:
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=UTC)
        seconds = math.ceil((retry_at - datetime.now(UTC)).total_seconds())

    if seconds <= 0:
        return 1
    return min(seconds, MAX_RETRY_AFTER_SECONDS)


def _response_preview(response: httpx.Response, *, deadline: float | None = None) -> str:
    limit = settings.WEBHOOK_MAX_RESPONSE_BODY_BYTES
    if limit <= 0:
        return ""

    captured = bytearray()
    for chunk in response.iter_bytes():
        # httpx read timeouts are per-read, not an end-to-end time limit.
        # A receiver that drips bytes can otherwise hold a delivery lease
        # far longer than its expected timeout and cause duplicate sends.
        if deadline is not None and time.monotonic() >= deadline:
            raise httpx.ReadTimeout("Receiver response exceeded delivery time budget.")
        remaining = limit - len(captured)
        if remaining <= 0:
            break
        captured.extend(chunk[:remaining])
        if len(captured) >= limit:
            break

    return bytes(captured).decode("utf-8", errors="replace")


def _signature(secret: str, timestamp: str, body: bytes) -> str:
    signed_payload = timestamp.encode() + b"." + body
    digest = hmac.new(secret.encode(), signed_payload, hashlib.sha256).hexdigest()
    return f"v1={digest}"


def _release_database_connection_before_network_wait() -> None:
    """Drop the current task's idle DB connection before external I/O.

    Celery's gevent pool monkey-patches thread-local state so Django's default
    connection wrapper is greenlet-local. In normal worker execution the lease
    transaction has completed here, so it is safe to close the connection and
    reconnect for the result write. The guard keeps Django TestCase's outer
    transaction intact and protects callers that intentionally wrap the task.
    """

    if not connection.in_atomic_block:
        connection.close()


def _queue_terminal_failure_alert(event: Event) -> None:
    """Publish after commit; outbox reconciler recovers failed publication."""
    from apps.alerts.tasks import enqueue_terminal_failure

    transaction.on_commit(lambda: enqueue_terminal_failure.delay(str(event.id)), robust=True)


def _fail_without_delivery(event: Event, error: str) -> None:
    event.status = Event.Status.FAILED
    event.terminal_http_failure_status = None
    event.last_error = error
    event.next_attempt_at = None
    event.delivery_lease_id = None
    event.delivery_lease_until = None
    event.save(
        update_fields=[
            "status",
            "last_error",
            "next_attempt_at",
            "delivery_lease_id",
            "delivery_lease_until",
            "terminal_http_failure_status",
        ]
    )
    record_terminal_event(event.endpoint.project_id, delivered=False)
    _queue_terminal_failure_alert(event)


@shared_task(bind=True, max_retries=None)
def deliver_event(self, event_id: str) -> None:
    processing_started = time.monotonic()
    lease_id = uuid.uuid4()
    retry_countdown = None
    attempt_number = None
    endpoint_url = None
    destination_version = None
    project_id = None
    body = None
    headers = None

    # Claim a short-lived lease while holding the row lock, then release the
    # transaction before any network I/O. This avoids holding a DB transaction
    # and row lock for the full outbound HTTP timeout.
    with transaction.atomic():
        event = (
            # Lock only the event lease; management locks workspace then endpoint.
            Event.objects.select_for_update(of=("self",))
            .select_related("endpoint__project__account")
            .get(id=event_id)
        )
        if event.status in {Event.Status.DELIVERED, Event.Status.FAILED}:
            return

        now = timezone.now()
        if (
            event.status == Event.Status.PENDING
            and event.next_attempt_at is not None
            and event.next_attempt_at > now
        ):
            retry_countdown = _seconds_until(event.next_attempt_at, now)
        elif (
            event.status == Event.Status.DELIVERING
            and event.delivery_lease_until is not None
            and event.delivery_lease_until > now
        ):
            retry_countdown = _seconds_until(event.delivery_lease_until, now)
        elif not event.endpoint.project.account.is_active:
            _fail_without_delivery(event, "Account is disabled.")
            return
        elif not event.endpoint.project.is_active:
            _fail_without_delivery(event, "Project is disabled.")
            return
        elif not event.endpoint.is_active:
            _fail_without_delivery(event, "Endpoint is disabled.")
            return
        else:
            attempt_number = event.attempt_count + 1
            try:
                validate_event_type(event.event_type)
            except ValidationError:
                _fail_without_delivery(event, "Event type cannot be sent as an HTTP header.")
                return
            snapshot = EventDeliverySnapshot.objects.filter(event=event).first()
            contract = None
            if settings.WEBHOOK_INGRESS_ENABLED or snapshot is not None:
                contract = EndpointDeliveryContract.objects.filter(
                    endpoint_id=event.endpoint_id
                ).first()
            if snapshot is None:
                # Freeze the default envelope too: adding a contract later must
                # not change an already-attempted event's body or authentication.
                # Older attempted events without a snapshot used that default.
                use_contract = (
                    settings.WEBHOOK_INGRESS_ENABLED
                    and contract is not None
                    and event.attempt_count == 0
                )
                snapshot = EventDeliverySnapshot.objects.create(
                    event=event,
                    payload_format=contract.payload_format if use_contract else "envelope",
                    field_map=contract.field_map if use_contract else {},
                    auth_mode=contract.auth_mode if use_contract else "signed",
                )
            try:
                body = render_body(event, snapshot.payload_format, snapshot.field_map)
                credential = ""
                if snapshot and snapshot.auth_mode != "signed":
                    if contract is not None and contract.auth_mode != snapshot.auth_mode:
                        raise InvalidDeliveryContract("Destination authentication mode changed.")
                    credential = contract.get_credential() if contract is not None else ""
                    if not credential:
                        raise InvalidDeliveryContract("Destination authentication is missing.")
            except InvalidDeliveryContract, ValueError, UnicodeError:
                _fail_without_delivery(event, "Destination delivery contract is invalid.")
                return
            try:
                signing_secret = event.endpoint.signing_secret
            except ValueError, ImproperlyConfigured:
                # Deployment/key recovery is not a receiver rejection. Keep the
                # event durable and uncharged for attempts until signing works.
                event.status = Event.Status.PENDING
                event.last_error = "Destination signing key unavailable."
                event.next_attempt_at = now + timedelta(seconds=60)
                event.delivery_lease_id = None
                event.delivery_lease_until = None
                event.save(
                    update_fields=[
                        "status",
                        "last_error",
                        "next_attempt_at",
                        "delivery_lease_id",
                        "delivery_lease_until",
                    ]
                )
                retry_countdown = 60
            else:
                timestamp = str(int(time.time()))
                headers = {
                    "Content-Type": "application/json",
                    "User-Agent": "Hookstride/0.3",
                    "X-Webhook-Id": str(event.id),
                    "X-Webhook-Destination": str(event.endpoint_id),
                    "X-Webhook-Event": event.event_type,
                    "X-Webhook-Timestamp": timestamp,
                    "X-Webhook-Signature": _signature(
                        signing_secret,
                        timestamp,
                        body,
                    ),
                }
                if snapshot is not None and snapshot.auth_mode == "bearer":
                    headers["Authorization"] = f"Bearer {credential}"
                elif snapshot is not None and snapshot.auth_mode == "api_key":
                    headers["X-Api-Key"] = credential
                endpoint_url = event.endpoint.url
                destination_version = event.endpoint.updated_at
                project_id = event.endpoint.project_id
                event.status = Event.Status.DELIVERING
                event.next_attempt_at = None
                event.delivery_lease_id = lease_id
                event.delivery_lease_until = now + timedelta(seconds=_delivery_lease_seconds())
                event.save(
                    update_fields=[
                        "status",
                        "next_attempt_at",
                        "delivery_lease_id",
                        "delivery_lease_until",
                    ]
                )

    recovery_generation = None
    if retry_countdown is None:
        # Advisory observation lookup must not prevent signed delivery.
        with suppress(DatabaseError):
            recovery_generation = django_recovery_observations.collection_generation(project_id)

    # A greenlet can now spend seconds waiting on a remote server. Avoid
    # retaining a Neon connection during that wait. The result-write below
    # obtains a fresh connection.
    _release_database_connection_before_network_wait()

    if retry_countdown is not None:
        raise self.retry(countdown=retry_countdown)

    started = time.monotonic()
    status_code = None
    internal_pre_dispatch_ms = None
    receiver_response_ms = None
    response_body = ""
    response_headers = {}
    error = ""
    retryable = True
    retry_after = None
    trusted_response = False

    try:
        # The isolated worker may not have external DNS. The hardened Squid
        # proxy resolves and filters the actual connection destination.
        validate_public_webhook_url(
            endpoint_url, resolve_dns=not bool(settings.WEBHOOK_EGRESS_PROXY)
        )
        receiver_started = time.monotonic()
        internal_pre_dispatch_ms = max(0, round((receiver_started - processing_started) * 1000))
        with httpx.stream(
            "POST",
            endpoint_url,
            content=body,
            headers=headers,
            timeout=settings.WEBHOOK_REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,
            trust_env=False,
            proxy=settings.WEBHOOK_EGRESS_PROXY or None,
        ) as response:
            receiver_response_ms = max(0, round((time.monotonic() - receiver_started) * 1000))
            status_code = response.status_code
            trusted_response = recovery_generation is not None and not any(
                name in response.headers for name in ("x-squid-error", "proxy-status")
            )
            response_headers = safe_headers(response.headers, response=True)
            if not 200 <= response.status_code < 300:
                error = f"Destination returned HTTP {response.status_code}."
                retryable = _is_retryable_status(response.status_code)
                if retryable:
                    retry_after = _retry_after_seconds(response)
            response_body = _response_preview(
                response,
                deadline=started + settings.WEBHOOK_REQUEST_TIMEOUT_SECONDS,
            )
    except ValidationError:
        error = "Destination URL validation failed."
        retryable = False
    except httpx.ReadTimeout:
        error = error or "Destination response read timed out."
    except httpx.HTTPError as exc:
        error = error or f"{type(exc).__name__} while contacting destination."

    duration_ms = max(0, int((time.monotonic() - started) * 1000))
    succeeded = status_code is not None and 200 <= status_code < 300 and not error
    observed_at = (
        timezone.now() if trusted_response and (succeeded or status_code == 503) else None
    )
    countdown = None

    with transaction.atomic():
        event = Event.objects.select_for_update().get(id=event_id)

        # A newer worker may have reclaimed an expired lease. Never let an old
        # worker overwrite the newer claimant's state.
        if event.delivery_lease_id != lease_id:
            return

        attempt = DeliveryAttempt.objects.create(
            event=event,
            attempt_number=attempt_number,
            status_code=status_code,
            duration_ms=duration_ms,
            internal_pre_dispatch_ms=internal_pre_dispatch_ms,
            receiver_response_ms=receiver_response_ms,
            request_method="POST",
            request_url=safe_url(endpoint_url),
            request_headers=safe_headers(headers),
            request_body=safe_body(body),
            response_headers=response_headers,
            response_body=safe_body(response_body),
            error=safe_text(error),
        )
        if observed_at is not None:
            try:
                with transaction.atomic():
                    django_recovery_observations.record_receiver_outcome(
                        attempt=attempt, project_id=project_id,
                        authority_generation=recovery_generation,
                        destination_id=event.endpoint_id,
                        destination_version=destination_version, observed_at=observed_at,
                        unavailable=not succeeded,
                    )
            except DatabaseError:
                # Advisory notices must never undo a successful delivery write.
                logger.warning("Django recovery observation deferred")
        record_delivery_attempt(project_id)
        event.attempt_count = attempt_number
        event.delivery_lease_id = None
        event.delivery_lease_until = None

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
                    "delivery_lease_id",
                    "delivery_lease_until",
                ]
            )
            record_terminal_event(project_id, delivered=True)
            return

        event.last_error = error or "Webhook delivery failed."
        if not retryable or attempt_number >= settings.WEBHOOK_MAX_ATTEMPTS:
            event.status = Event.Status.FAILED
            # Record the terminal cause in the same transaction as the event and attempt.
            event.terminal_http_failure_status = (
                status_code if status_code is not None and 300 <= status_code <= 599 else None
            )
            event.next_attempt_at = None
            event.save(
                update_fields=[
                    "status",
                    "last_error",
                    "next_attempt_at",
                    "attempt_count",
                    "delivery_lease_id",
                    "delivery_lease_until",
                    "terminal_http_failure_status",
                ]
            )
            record_terminal_event(project_id, delivered=False)
            _queue_terminal_failure_alert(event)
            return

        countdown = retry_after or _backoff_seconds(attempt_number)
        event.status = Event.Status.PENDING
        event.next_attempt_at = timezone.now() + timedelta(seconds=countdown)
        event.save(
            update_fields=[
                "status",
                "last_error",
                "next_attempt_at",
                "attempt_count",
                "delivery_lease_id",
                "delivery_lease_until",
            ]
        )

    raise self.retry(countdown=countdown)


@shared_task
def reconcile_delivery_queue() -> int:
    """Re-enqueue due pending events and stale delivery leases.

    Duplicate task publication is safe because `deliver_event` acquires a
    database-backed delivery lease before making network calls. This reconciler
    closes the gap when broker publication is interrupted after an event has
    already been committed, or when a worker dies and leaves a stale lease.
    """

    now = timezone.now()
    due_pending = Q(status=Event.Status.PENDING) & (
        Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now)
    )
    stale_delivery = Q(status=Event.Status.DELIVERING) & (
        Q(delivery_lease_until__isnull=True) | Q(delivery_lease_until__lte=now)
    )
    event_ids = list(
        Event.objects.filter(due_pending | stale_delivery)
        .order_by("created_at")
        .values_list("id", flat=True)[: settings.WEBHOOK_RECONCILE_BATCH_SIZE]
    )

    for event_id in event_ids:
        deliver_event.delay(str(event_id))

    return len(event_ids)


@shared_task(ignore_result=True)
def record_worker_heartbeat() -> None:
    """Prove Beat can publish a job and a worker can execute it."""
    from django.core.cache import cache

    cache.set("webhook_delivery_worker_heartbeat", timezone.now().isoformat(), timeout=180)


@shared_task(ignore_result=True)
def prune_expired_terminal_events() -> None:
    """Daily terminal-event retention; keep pending and in-flight deliveries."""
    from django.core.management import call_command

    call_command("prune_webhook_data")
    call_command("prune_inbound_messages")
