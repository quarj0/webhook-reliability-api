"""Opt-in, project-scoped terminal delivery failure notifications.

No raw webhook bodies, receiver URLs, secrets, response previews or API keys
appear in email, outbox rows or logs. Automatic retries do not generate alerts.
"""

import logging
import uuid
from datetime import UTC, timedelta

import httpx
from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.controlplane.models import AccountMembership
from apps.events import go_history
from apps.webhooks.models import DeliveryAttempt, Event

from .channels import FANOUT, active_channel, channel_defaults, send_external
from .fanout_worker import dispatch_due, reserve_alert
from .issues import failure_http_status, is_muted, outbox_issue_muted
from .models import FailureAlertOutbox, FailureAlertPreference, FailureAlertRateWindow
from .policy import MAX_PER_PROJECT_HOUR as MAX_PER_PROJECT_HOUR
from .policy import locked_window
from .transport import EMAIL_RETRY_MAX_AGE, require_email_acceptance

logger = logging.getLogger(__name__)
MAX_PAID_TEST_EMAILS_PER_HOUR = 5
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
        issue_status = failure_http_status(event)
        muted = is_muted(event.endpoint.project_id, event.endpoint_id, issue_status)
        if not muted:
            counter, limit = locked_window(event.endpoint.project_id)
            suppressed = counter.reserved_count >= limit
        else:
            suppressed = True
        outbox, created = FailureAlertOutbox.objects.get_or_create(
            event=event,
            defaults={
                "project_id": event.endpoint.project_id,
                "owner": preference.owner,
                "recipient_email": preference.owner.email.strip(),
                "issue_http_status": issue_status,
                **channel_defaults(event.endpoint.project_id, preference.owner_id),
                "status": (
                    FailureAlertOutbox.Status.SUPPRESSED
                    if suppressed else FailureAlertOutbox.Status.PENDING
                ),
            },
        )
        if muted:
            return created
        if created:
            reserve_alert(counter, outbox, suppressed=suppressed)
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
    alerts_url = f"{origin}/dashboard/projects/{outbox.project_id}/alerts"
    alert_action = (
        f"Ignore or snooze repeats of this issue: {alerts_url}?issue={outbox.pk}\n"
        if outbox.http_issue_status is not None else ""
    )
    return {
        "from": settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM,
        "to": [outbox.recipient_email],
        "subject": "Hookstride: a webhook delivery failed",
        "text": (
            "A webhook event reached terminal failed status in your Hookstride project.\n\n"
            f"Event ID: {event_id}\n"
            f"Review the delivery attempts: {url}\n\n"
            "This notification does not include webhook contents or receiver responses.\n"
            f"{alert_action}"
            f"To pause all alerts, open: {alerts_url}\n"
        ),
    }


def _send_email(outbox, *, channel_attempt=None):
    if not settings.RESEND_API_KEY or not (settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM):
        raise RuntimeError("email_not_configured")
    from apps.billing.credit_hold_notices import observe_alert_delivery

    started = timezone.now()
    try:
        response = httpx.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": "Bearer " + settings.RESEND_API_KEY,
                "Idempotency-Key": "hookstride-terminal-failure-" + str(outbox.id),
            },
            json=_safe_message(outbox),
            timeout=10,
        )
        require_email_acceptance(response)
    except (httpx.HTTPError, RuntimeError) as exc:
        observe_alert_delivery(started, error=exc)
        raise
    # A provider may replay an old acceptance on a retry. Only a first
    # attempt supplies fresh evidence. Never initiate a separate probe.
    if (outbox.attempts if channel_attempt is None else channel_attempt) == 1:
        observe_alert_delivery(started, response=response)


def _legacy_failure_send_authorized(outbox, preference):
    return bool(
        preference is not None
        and preference.enabled
        and preference.owner_id == outbox.owner_id
        and preference.project_id == outbox.project_id
        and owner_is_verified(preference)
        and outbox.recipient_email.casefold() == preference.owner.email.strip().casefold()
        and (not outbox.go_event_id or go_terminal_alerts_enabled(preference.project))
        and active_channel(outbox)
        and not outbox_issue_muted(outbox)
    )


def _suppress_failure(outbox):
    outbox.status = FailureAlertOutbox.Status.SUPPRESSED
    outbox.lease_id = None
    outbox.lease_until = None
    outbox.next_attempt_at = None
    outbox.save(update_fields=["status", "lease_id", "lease_until", "next_attempt_at"])


@shared_task(ignore_result=True)
def deliver_failure_alerts():
    """Recover expired claims; never hold a DB lock across network I/O."""
    dispatch_due()
    now = timezone.now()
    due = Q(status=FailureAlertOutbox.Status.PENDING) & (
        Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now)
    )
    stale = Q(status=FailureAlertOutbox.Status.SENDING) & (
        Q(lease_until__isnull=True) | Q(lease_until__lte=now)
    )
    ids = list(
        FailureAlertOutbox.objects.filter(due | stale).exclude(channel_kind=FANOUT)
        .order_by("created_at").values_list("id", flat=True)[:MAX_BATCH]
    )
    for outbox_id in ids:
        with transaction.atomic():
            outbox = (
                FailureAlertOutbox.objects.select_for_update()
                .select_related("owner", "project__account")
                .filter(pk=outbox_id).first()
            )
            if outbox is None or outbox.status not in (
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
            if not _legacy_failure_send_authorized(outbox, pref):
                _suppress_failure(outbox)
                continue
            if outbox.attempts >= MAX_SEND_ATTEMPTS or (
                outbox.channel_kind == "email" and outbox.attempts > 0
                and outbox.created_at <= timezone.now() - EMAIL_RETRY_MAX_AGE
            ):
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
        # Current owner, opt-in, issue, channel and Go authority may have changed
        # since the reservation. Repeat the checks without holding DB locks
        # across provider I/O, then prove the exact lease is still live.
        pref = FailureAlertPreference.objects.select_related("owner", "project__account").filter(
            project_id=outbox.project_id, enabled=True, owner_id=outbox.owner_id,
        ).first()
        if not _legacy_failure_send_authorized(outbox, pref):
            with transaction.atomic():
                current = FailureAlertOutbox.objects.select_for_update().filter(
                    pk=outbox_id, status=FailureAlertOutbox.Status.SENDING, lease_id=claim,
                    lease_until__gt=timezone.now(),
                ).first()
                if current is not None:
                    _suppress_failure(current)
            continue
        if not FailureAlertOutbox.objects.filter(
            pk=outbox_id, status=FailureAlertOutbox.Status.SENDING, lease_id=claim,
            lease_until__gt=timezone.now(),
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
            current = FailureAlertOutbox.objects.select_for_update().filter(
                pk=outbox_id, lease_id=claim,
            ).first()
            if current is None:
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
def send_test_failure_alert(project_id, owner_id, window_id=None, test_ordinal=1):
    """Handle both legacy and durably reserved test tasks, never event failures."""
    preference = (
        FailureAlertPreference.objects.select_related("owner", "project__account")
        .filter(project_id=project_id, owner_id=owner_id, enabled=True)
        .first()
    )
    from .fanout_settings import email_tests_allowed
    if not email_tests_allowed(project_id, owner_id):
        return
    if preference is None or not owner_is_verified(preference):
        return
    if not settings.RESEND_API_KEY or not (settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM):
        return
    now = timezone.now().astimezone(UTC)
    hour = now.strftime("%Y%m%d%H")
    if window_id is not None:
        if type(test_ordinal) is not int or not 1 <= test_ordinal <= MAX_PAID_TEST_EMAILS_PER_HOUR:
            return
        window = FailureAlertRateWindow.objects.filter(
            pk=window_id, project_id=project_id, test_email_count__gte=test_ordinal,
        ).first()
        if window is None or not (
            window.window_start <= now < window.window_start + timedelta(hours=1)
        ):
            return
        hour = window.window_start.astimezone(UTC).strftime("%Y%m%d%H")
    elif test_ordinal != 1:
        return
    from apps.billing.credit_hold_notices import observe_alert_delivery

    idempotency_key = f"hookstride-alert-test-{project_id}-{hour}"
    if test_ordinal != 1:
        idempotency_key += f"-{test_ordinal}"
    try:
        response = httpx.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": "Bearer " + settings.RESEND_API_KEY,
                "Idempotency-Key": idempotency_key,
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
        require_email_acceptance(response)
    except (httpx.HTTPError, RuntimeError) as exc:
        observe_alert_delivery(now, error=exc)
        logger.warning("Delivery alert test deferred (%s)", type(exc).__name__)
    else:
        observe_alert_delivery(now, response=response)
