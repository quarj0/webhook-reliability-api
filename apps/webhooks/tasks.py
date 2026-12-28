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
from django.utils import timezone

from apps.alerts import django_recovery_observations
from apps.ingress.delivery_contracts import InvalidDeliveryContract, render_body
from apps.ingress.models import EndpointDeliveryContract, EventDeliverySnapshot

from .delivery_failure import (
    DESTINATION_POLICY_DENIED,
    HTTP_POOL_UNAVAILABLE,
    PROXY_TCP_UNAVAILABLE,
    PROXY_UNAVAILABLE,
    SIGNING_KEY_UNAVAILABLE,
    DeliveryDeadlineExceeded,
    delivery_deadline,
)
from .delivery_network import ProxyConnectionUnavailable, stream_delivery
from .delivery_recovery import log_recovery, recover_delivery_queue
from .delivery_state import acknowledged_attempt
from .log_redaction import safe_body, safe_headers, safe_text, safe_url
from .models import DeliveryAttempt, Event
from .payloads import validate_event_type
from .security import validate_public_webhook_url
from .standard_webhooks import signing_headers
from .usage import record_delivery_attempt, record_terminal_event

RETRYABLE_STATUS_CODES = {408, 409, 425, 429}
MAX_RETRY_AFTER_SECONDS = 24 * 60 * 60


def _backoff_seconds(attempt_number: int) -> int:
    schedule = [30, 120, 600, 3600, 21600]
    index = min(max(attempt_number - 1, 0), len(schedule) - 1)
    return schedule[index]


def _delivery_lease_seconds() -> int:
    minimum = math.ceil(settings.WEBHOOK_REQUEST_TIMEOUT_SECONDS) + 15
    return max(settings.WEBHOOK_DELIVERY_LEASE_SECONDS, minimum)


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
            "delivery_lease_until", "terminal_http_failure_status",
        ]
    )
    record_terminal_event(event.endpoint.project_id, delivered=False)
    _queue_terminal_failure_alert(event)


def _defer_infrastructure(event, error):
    event.status = Event.Status.PENDING
    event.last_error = error
    event.next_attempt_at = timezone.now() + timedelta(seconds=60)
    event.delivery_lease_id = None
    event.delivery_lease_until = None
    event.delivery_publish_after = None
    event.save(update_fields=[
        "status", "last_error", "next_attempt_at", "delivery_lease_id",
        "delivery_lease_until", "delivery_publish_after",
    ])
    log_recovery(logging.WARNING, "delivery_infrastructure_deferred",
                 event_id=str(event.pk), reason=error)


def _restore_acknowledged_delivery(event):
    attempt = acknowledged_attempt(event)
    if attempt is None and event.delivered_at is None:
        return False
    if attempt is not None:
        event.attempt_count = max(event.attempt_count, attempt.attempt_number)
        event.delivered_at = event.delivered_at or attempt.created_at
    event.status = Event.Status.DELIVERED
    event.last_error = ""
    event.next_attempt_at = None
    event.delivery_lease_id = None
    event.delivery_lease_until = None
    event.delivery_publish_after = None
    event.save(update_fields=[
        "status", "attempt_count", "delivered_at", "last_error", "next_attempt_at",
        "delivery_lease_id", "delivery_lease_until", "delivery_publish_after",
    ])
    # This repairs a legacy inconsistency using an existing receipt. It never
    # creates an attempt or charges quotas, and does not re-count monthly usage.
    log_recovery(logging.WARNING, "delivery_receipt_reconciled", event_id=str(event.pk))
    return True


@shared_task(
    ignore_result=True, time_limit=math.ceil(settings.WEBHOOK_REQUEST_TIMEOUT_SECONDS) + 12,
)
def deliver_event(event_id: str) -> None:
    try:
        _deliver_event(event_id)
    except DatabaseError as exc:
        log_recovery(logging.ERROR, "delivery_database_failed", event_id=event_id,
                     reason=type(exc).__name__)
        # A failed claim leaves the event due. A failed result write leaves the
        # lease for independent recovery, including when commit outcome is unknown.


def _deliver_event(event_id: str) -> None:
    processing_started = time.monotonic()
    lease_id = uuid.uuid4()

    # Lock only the event. Joined tenant rows must not serialize all deliveries
    # for a project or block its API quota transactions.
    with transaction.atomic():
        event = (
            Event.objects.select_for_update(of=("self",))
            .select_related("endpoint__project__account")
            .filter(pk=event_id)
            .first()
        )
        if event is None or event.status in {Event.Status.DELIVERED, Event.Status.FAILED}:
            return

        now = timezone.now()
        if (
            event.status == Event.Status.PENDING
            and event.next_attempt_at is not None
            and event.next_attempt_at > now
        ):
            return
        recovering = event.status == Event.Status.DELIVERING
        if (
            recovering
            and event.delivery_lease_id is not None
            and event.delivery_lease_until is not None
            and event.delivery_lease_until > now
        ):
            return
        if _restore_acknowledged_delivery(event):
            return

        if not event.endpoint.project.account.is_active:
            _fail_without_delivery(event, "Account is disabled.")
            return
        if not event.endpoint.project.is_active:
            _fail_without_delivery(event, "Project is disabled.")
            return
        if not event.endpoint.is_active:
            _fail_without_delivery(event, "Endpoint is disabled.")
            return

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
            # Freeze the default envelope too. Adding a contract later must
            # preserve an already-attempted event's body or authentication.
            use_contract = (
                settings.WEBHOOK_INGRESS_ENABLED
                and contract is not None
                and event.attempt_count == 0
                and not recovering
            )
            snapshot = EventDeliverySnapshot.objects.create(
                event=event,
                payload_format=contract.payload_format if use_contract else "envelope",
                field_map=contract.field_map if use_contract else {},
                auth_mode=contract.auth_mode if use_contract else "signed",
            )
        try:
            body = render_body(event, snapshot.payload_format, snapshot.field_map)
            if snapshot.auth_mode != "signed" and (
                contract is None or contract.auth_mode != snapshot.auth_mode
            ):
                raise InvalidDeliveryContract("Destination authentication mode changed.")
        except (InvalidDeliveryContract, ValueError, UnicodeError):
            _fail_without_delivery(event, "Destination delivery contract is invalid.")
            return
        try:
            credential = contract.get_credential() if snapshot.auth_mode != "signed" else ""
            signing_secret = event.endpoint.signing_secret
        except (ValueError, ImproperlyConfigured):
            _defer_infrastructure(event, SIGNING_KEY_UNAVAILABLE)
            return
        if snapshot.auth_mode != "signed" and not credential:
            _fail_without_delivery(event, "Destination delivery contract is invalid.")
            return

        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "Hookstride/0.3",
            "X-Webhook-Id": str(event.id),
            "X-Webhook-Destination": str(event.endpoint_id),
            "X-Webhook-Event": event.event_type,
        }
        try:
            if event.endpoint.signing_protocol == "standard_webhooks":
                headers.update(signing_headers(signing_secret, str(event.id), timestamp, body))
            elif event.endpoint.signing_protocol == "hookstride_hmac":
                headers.update({
                    "X-Webhook-Timestamp": timestamp,
                    "X-Webhook-Signature": _signature(signing_secret, timestamp, body),
                })
            else:
                raise ValueError("Unknown signing protocol.")
        except ValueError:
            _defer_infrastructure(event, SIGNING_KEY_UNAVAILABLE)
            return
        if snapshot.auth_mode == "bearer":
            headers["Authorization"] = f"Bearer {credential}"
        elif snapshot.auth_mode == "api_key":
            headers["X-Api-Key"] = credential
        endpoint_url = event.endpoint.url
        destination_version = event.endpoint.updated_at
        project_id = event.endpoint.project_id
        ready_since = (
            (event.delivery_lease_until if recovering else event.next_attempt_at)
            or event.created_at
        )
        event.status = Event.Status.DELIVERING
        event.next_attempt_at = None
        event.delivery_lease_id = lease_id
        event.delivery_lease_until = timezone.now() + timedelta(seconds=_delivery_lease_seconds())
        event.delivery_publish_after = None
        event.save(update_fields=[
            "status", "next_attempt_at", "delivery_lease_id", "delivery_lease_until",
            "delivery_publish_after",
        ])

    recovery_generation = None
    with suppress(DatabaseError):
        recovery_generation = django_recovery_observations.collection_generation(project_id)
    _release_database_connection_before_network_wait()
    wait_seconds = max(0, round((now - ready_since).total_seconds(), 3))
    if recovering or wait_seconds > 60:
        log_recovery(
            logging.INFO,
            "interrupted_delivery_reclaimed" if recovering else "delivery_queue_delay",
            event_id=event_id, wait_seconds=wait_seconds, attempt_number=attempt_number,
        )

    started = time.monotonic()
    internal_pre_dispatch_ms = None
    receiver_response_ms = None
    status_code = None
    response_body = ""
    response_headers = {}
    error = ""
    retryable = True
    retry_after = None

    infrastructure_error = ""
    trusted_response = False
    try:
        # Squid resolves and filters the actual connection destination in production.
        with delivery_deadline(settings.WEBHOOK_REQUEST_TIMEOUT_SECONDS):
            validate_public_webhook_url(
                endpoint_url, resolve_dns=not bool(settings.WEBHOOK_EGRESS_PROXY)
            )
            receiver_started = time.monotonic()
            internal_pre_dispatch_ms = max(0, int((receiver_started - processing_started) * 1000))
            with stream_delivery(
                "POST",
                endpoint_url,
                content=body,
                headers=headers,
                timeout=settings.WEBHOOK_REQUEST_TIMEOUT_SECONDS,
                follow_redirects=False,
                trust_env=False,
                proxy=settings.WEBHOOK_EGRESS_PROXY or None,
            ) as response:
                receiver_response_ms = max(0, int((time.monotonic() - receiver_started) * 1000))
                status_code = response.status_code
                response_headers = safe_headers(response.headers, response=True)
                if not 200 <= status_code < 300:
                    error = f"Destination returned HTTP {status_code}."
                    retryable = _is_retryable_status(status_code)
                    if retryable:
                        retry_after = _retry_after_seconds(response)
                response_body = _response_preview(
                    response, deadline=started + settings.WEBHOOK_REQUEST_TIMEOUT_SECONDS,
                )
                trusted_response = True
    except ValidationError:
        error = "Destination URL validation failed."
        retryable = False
    except ProxyConnectionUnavailable:
        infrastructure_error = PROXY_TCP_UNAVAILABLE
    except httpx.ProxyError as exc:
        if str(exc).split(maxsplit=1)[:1] == ["403"]:
            error = DESTINATION_POLICY_DENIED
            retryable = False
        else:
            infrastructure_error = PROXY_UNAVAILABLE
    except httpx.PoolTimeout:
        infrastructure_error = HTTP_POOL_UNAVAILABLE
    except (httpx.ReadTimeout, DeliveryDeadlineExceeded):
        error = error or "Destination response read timed out."
    except httpx.HTTPError as exc:
        error = error or f"{type(exc).__name__} while contacting destination."

    duration_ms = max(0, int((time.monotonic() - started) * 1000))
    succeeded = status_code is not None and 200 <= status_code < 300
    observed_at = (
        timezone.now() if trusted_response and (succeeded or status_code == 503) else None
    )

    with transaction.atomic():
        event = Event.objects.select_for_update().get(id=event_id)

        # A newer worker may have reclaimed an expired lease. Never let an old
        # worker overwrite the newer claimant's state.
        if event.delivery_lease_id != lease_id:
            return

        if infrastructure_error and status_code is None:
            _defer_infrastructure(event, infrastructure_error)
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
            error="" if succeeded else safe_text(error),
        )
        if recovery_generation is not None and observed_at is not None:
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
                log_recovery(logging.WARNING, "django_recovery_observation_deferred",
                             event_id=event_id)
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

    # The due timestamp is durable. Do not put long countdown tasks on Redis.


@shared_task
def reconcile_delivery_queue() -> int:
    """Legacy Beat entry point and redundant wakeup when Beat is available."""
    return recover_delivery_queue()


@shared_task(ignore_result=True)
def record_worker_heartbeat() -> None:
    """Prove the task pipeline; sample the worker's DB route in idle mode."""
    from django.core.cache import cache

    from config.database_health import database_health

    key = "webhook_delivery_worker_heartbeat"
    try:
        sample = database_health("worker")
        healthy = sample["ok"]
    except Exception:
        healthy = False
    if not healthy:
        # API/Beat may reach PostgreSQL while this worker's private path is down.
        # Do not leave a fresh healthy marker or log connection credentials.
        cache.delete(key)
        return
    cache.set(key, timezone.now().isoformat(), timeout=180)
    cache.set("webhook_delivery_worker_database_sample", sample, timeout=180)


@shared_task(ignore_result=True)
def prune_expired_terminal_events() -> None:
    """Daily terminal-event retention; keep pending and in-flight deliveries."""
    from django.core.management import call_command

    call_command("prune_webhook_data")
    call_command("prune_inbound_messages")
