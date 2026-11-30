"""Opt-in, project-scoped terminal delivery failure notifications.

No raw webhook bodies, receiver URLs, secrets, response previews or API keys
appear in email, outbox rows or logs. Automatic retries do not generate alerts.
"""

import logging
import uuid
from datetime import timedelta

import httpx
from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.controlplane.models import AccountMembership
from apps.events import go_history
from apps.webhooks.models import DeliveryAttempt, Event

from .channels import active_channel, channel_defaults, send_external
from .credits import reserve_paid_notification
from .models import (
    ExternalNotificationTest,
    FailureAlertOutbox,
    FailureAlertPreference,
    FailureAlertRateWindow,
)
from .policy import MAX_PER_PROJECT_HOUR as MAX_PER_PROJECT_HOUR
from .policy import locked_window

logger = logging.getLogger(__name__)
MAX_SEND_ATTEMPTS = 5
SEND_LEASE_SECONDS = 60
MAX_BATCH = 20


def owner_is_verified(preference):
    """Only the active workspace owner may receive notifications."""
    owner = preference.owner
    email = (owner.email or "").strip()
    if (not owner.is_active or not preference.project.is_active or not email
            or email.casefold() != owner.username.casefold()):
        return False
    return AccountMembership.objects.filter(
        user=owner, account_id=preference.project.account_id,
        role=AccountMembership.Role.OWNER, is_active=True,
        account__is_active=True,
    ).exists()


def queue_failure(event_id):
    """Reserve a bounded hourly slot once per terminal failed event."""
    with transaction.atomic():
        event = Event.objects.select_related("endpoint__project").get(pk=event_id)
        if event.status != Event.Status.FAILED:
            return False
        if FailureAlertOutbox.objects.filter(event=event).exists():
            return False
        preference = (
            FailureAlertPreference.objects.select_for_update()
            .select_related("owner", "project__account")
            .filter(project_id=event.endpoint.project_id, enabled=True)
            .first()
        )
        if preference is None or not owner_is_verified(preference):
            return False
        counter, limit = locked_window(event.endpoint.project_id)
        suppressed = counter.reserved_count >= limit
        outbox, created = FailureAlertOutbox.objects.get_or_create(
            event=event,
            defaults={
                "project_id": event.endpoint.project_id,
                "owner": preference.owner,
                "recipient_email": preference.owner.email.strip(),
                **channel_defaults(event.endpoint.project_id, preference.owner_id),
                "status": (
                    FailureAlertOutbox.Status.SUPPRESSED
                    if suppressed else FailureAlertOutbox.Status.PENDING
                ),
            },
        )
        if created and not active_channel(outbox):
            outbox.status = FailureAlertOutbox.Status.SUPPRESSED
            outbox.save(update_fields=["status"])
        elif created and not suppressed:
            counter.reserved_count += 1
            counter.save(update_fields=["reserved_count"])
        elif created:
            reserve_paid_notification(counter, outbox)
        return created


@shared_task(ignore_result=True)
def enqueue_terminal_failure(event_id):
    try:
        queue_failure(event_id)
    except Event.DoesNotExist:
        return


def go_terminal_alerts_enabled(project):
    return settings.GO_TERMINAL_ALERTS_ENABLED and go_history.uses_go_history(project)


def _safe_message(outbox):
    event_id = outbox.event_id or outbox.go_event_id
    origin = getattr(settings, "HOOKSTRIDE_FRONTEND_ORIGIN", "").rstrip("/")
    if not origin.startswith("https://") or "@" in origin or "?" in origin:
        origin = "https://hookstride.com"
    url = f"{origin}/dashboard/projects/{outbox.project_id}/events/{event_id}"
    return {
        "from": settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM,
        "to": [outbox.recipient_email],
        "subject": "Hookstride: a webhook delivery failed",
        "text": (
            "A webhook event reached terminal failed status in your Hookstride project.\n\n"
            f"Event ID: {event_id}\n"
            f"Review the delivery attempts: {url}\n\n"
            "This notification does not include webhook contents or receiver responses.\n"
            f"To pause alerts, open: {origin}/dashboard/projects/{outbox.project_id}/alerts\n"
        ),
    }


def _send_email(outbox):
    if not settings.RESEND_API_KEY or not (settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM):
        raise RuntimeError("email_not_configured")
    response = httpx.post(
        "https://api.resend.com/emails",
        headers={
            "Authorization": "Bearer " + settings.RESEND_API_KEY,
            "Idempotency-Key": "hookstride-terminal-failure-" + str(outbox.id),
        },
        json=_safe_message(outbox),
        timeout=10,
    )
    response.raise_for_status()


@shared_task(ignore_result=True)
def deliver_failure_alerts():
    """Recover expired claims; never hold a DB lock across network I/O."""
    now = timezone.now()
    due = Q(status=FailureAlertOutbox.Status.PENDING) & (
        Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now)
    )
    stale = Q(status=FailureAlertOutbox.Status.SENDING) & (
        Q(lease_until__isnull=True) | Q(lease_until__lte=now)
    )
    ids = list(
        FailureAlertOutbox.objects.filter(due | stale)
        .order_by("created_at").values_list("id", flat=True)[:MAX_BATCH]
    )
    for outbox_id in ids:
        with transaction.atomic():
            outbox = (
                FailureAlertOutbox.objects.select_for_update()
                .select_related("owner", "project__account")
                .get(pk=outbox_id)
            )
            if outbox.status not in (
                FailureAlertOutbox.Status.PENDING, FailureAlertOutbox.Status.SENDING
            ):
                continue
            if (
                outbox.status == FailureAlertOutbox.Status.SENDING
                and outbox.lease_until is not None
                and outbox.lease_until > timezone.now()
            ):
                continue
            if outbox.next_attempt_at and outbox.next_attempt_at > timezone.now():
                continue
            pref = (
                FailureAlertPreference.objects.select_related("owner", "project__account")
                .filter(project=outbox.project, enabled=True, owner=outbox.owner)
                .first()
            )
            if (
                pref is None or not owner_is_verified(pref)
                or outbox.recipient_email.casefold() != pref.owner.email.strip().casefold()
                or (outbox.go_event_id and not go_terminal_alerts_enabled(outbox.project))
                or not active_channel(outbox)
            ):
                outbox.status = FailureAlertOutbox.Status.SUPPRESSED
                outbox.lease_id = None
                outbox.lease_until = None
                outbox.save(update_fields=["status", "lease_id", "lease_until"])
                continue
            if outbox.attempts >= MAX_SEND_ATTEMPTS:
                outbox.status = FailureAlertOutbox.Status.EXHAUSTED
                outbox.lease_id = None
                outbox.lease_until = None
                outbox.next_attempt_at = None
                outbox.save(update_fields=["status", "lease_id", "lease_until", "next_attempt_at"])
                continue
            claim = uuid.uuid4()
            outbox.status = FailureAlertOutbox.Status.SENDING
            outbox.lease_id = claim
            outbox.lease_until = timezone.now() + timedelta(seconds=SEND_LEASE_SECONDS)
            outbox.attempts += 1
            outbox.save(update_fields=["status", "lease_id", "lease_until", "attempts"])
        # A pause may have invalidated the claim while the DB lock was released.
        if not FailureAlertOutbox.objects.filter(
            pk=outbox_id, status=FailureAlertOutbox.Status.SENDING, lease_id=claim
        ).exists():
            continue
        try:
            if outbox.channel_kind == "email":
                _send_email(outbox)
            else:
                send_external(outbox, _safe_message(outbox), kind="delivery.failed")
            accepted = True
        except (httpx.HTTPError, RuntimeError) as exc:
            accepted = False
            logger.warning("Delivery alert notification deferred (%s)", type(exc).__name__)
        with transaction.atomic():
            current = FailureAlertOutbox.objects.select_for_update().get(pk=outbox_id)
            if current.lease_id != claim:
                continue
            current.lease_id = None
            current.lease_until = None
            if accepted:
                current.status = FailureAlertOutbox.Status.SENT
                current.sent_at = timezone.now()
                current.next_attempt_at = None
            elif current.attempts >= MAX_SEND_ATTEMPTS:
                current.status = FailureAlertOutbox.Status.EXHAUSTED
                current.next_attempt_at = None
            else:
                current.status = FailureAlertOutbox.Status.PENDING
                delay = (30, 120, 600, 3600)[min(current.attempts - 1, 3)]
                current.next_attempt_at = timezone.now() + timedelta(seconds=delay)
            current.save(update_fields=[
                "status", "lease_id", "lease_until", "sent_at", "next_attempt_at"
            ])


@shared_task(ignore_result=True)
def reconcile_failure_alerts():
    """Recover failed events when a task publication after commit was lost."""
    eligible = "endpoint__project__failure_alert_preference"
    cutoff = F(eligible + "__updated_at")
    events = (
        Event.objects.filter(
            status=Event.Status.FAILED,
            endpoint__project__failure_alert_preference__enabled=True,
            created_at__gte=timezone.now() - timedelta(days=30),
            failure_alert__isnull=True,
        )
        .filter(
            Q(attempts__created_at__gte=cutoff)
            | Q(attempts__isnull=True, created_at__gte=cutoff)
        )
        .distinct()
        .order_by("created_at")
        .values_list("id", flat=True)[:200]
    )
    for event_id in list(events):
        event = Event.objects.filter(pk=event_id).select_related("endpoint").first()
        if event is None:
            continue
        pref = FailureAlertPreference.objects.filter(
            project_id=event.endpoint.project_id, enabled=True
        ).first()
        if pref is None:
            continue
        latest_attempt = DeliveryAttempt.objects.filter(
            event_id=event_id
        ).order_by("-created_at").first()
        failed_after_opt_in = (
            latest_attempt.created_at if latest_attempt else event.created_at
        )
        if failed_after_opt_in >= pref.updated_at:
            queue_failure(event_id)

@shared_task(ignore_result=True)
def send_test_failure_alert(project_id, owner_id, window_id=None):
    """Send only a durably admitted test in its reserved UTC hour."""
    preference = (
        FailureAlertPreference.objects.select_related("owner", "project__account")
        .filter(project_id=project_id, owner_id=owner_id, enabled=True)
        .first()
    )
    if preference is None or not owner_is_verified(preference):
        return
    if not settings.RESEND_API_KEY or not (settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM):
        return
    window = FailureAlertRateWindow.objects.filter(
        pk=window_id, project_id=project_id, test_reserved=True,
    ).first()
    if window is None or not window.window_start <= timezone.now() < (
        window.window_start + timedelta(hours=1)
    ):
        return
    hour = window.window_start.strftime("%Y%m%d%H")
    try:
        response = httpx.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": "Bearer " + settings.RESEND_API_KEY,
                "Idempotency-Key": f"hookstride-alert-test-{project_id}-{hour}",
            },
            json={
                "from": settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM,
                "to": [preference.owner.email.strip()],
                "subject": "Hookstride delivery alerts: test notification",
                "text": (
                    "This is a test of your opt-in delivery failure alerts. "
                    "No webhook failed and no event data was included.\n"
                    "Manage alerts from your project dashboard."
                ),
            },
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("Delivery alert test deferred (%s)", type(exc).__name__)


@shared_task(ignore_result=True)
def deliver_external_notification_tests():
    """Single-attempt tests: never resend an ambiguous external test."""
    now = timezone.now()
    expired = now - timedelta(seconds=60)
    ExternalNotificationTest.objects.filter(
        status="sending", claimed_at__lte=expired,
    ).update(status="exhausted")
    ids = list(ExternalNotificationTest.objects.filter(
        status="pending",
    ).order_by("created_at", "pk").values_list("pk", flat=True)[:MAX_BATCH])
    for pk in ids:
        with transaction.atomic():
            row = ExternalNotificationTest.objects.select_for_update().filter(
                pk=pk, status="pending",
            ).select_related("window", "project__account", "owner").first()
            if row is None:
                continue
            pref = FailureAlertPreference.objects.filter(
                project_id=row.project_id, owner_id=row.owner_id, enabled=True,
            ).select_related("owner", "project__account").first()
            if (
                pref is None or not owner_is_verified(pref)
                or not active_channel(row)
                or not row.window.window_start <= timezone.now()
                < row.window.window_start + timedelta(hours=1)
            ):
                row.status = "suppressed"
                row.save(update_fields=["status"])
                continue
            row.status = "sending"
            row.claimed_at = timezone.now()
            row.save(update_fields=["status", "claimed_at"])
        try:
            send_external(row, {
                "subject": "Hookstride: test notification",
                "text": "This is a test of your selected alert channel. No webhook failed.",
            }, kind="notification.test")
        except (httpx.HTTPError, RuntimeError):
            ExternalNotificationTest.objects.filter(pk=pk, status="sending").update(
                status="exhausted",
            )
        else:
            ExternalNotificationTest.objects.filter(pk=pk, status="sending").update(
                status="sent", sent_at=timezone.now(),
            )
