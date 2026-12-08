"""Reserve one logical alert and track a bounded delivery per enabled channel."""
import logging
import uuid
from datetime import timedelta

import httpx
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.webhooks.models import Endpoint

from .channels import FANOUT, active_channel, send_configured_external
from .credits import reserve_paid_notification
from .fanout_settings import eligible_channels
from .issues import group_failure_email, is_muted
from .models import (
    AlertChannelDelivery,
    FailureAlertOutbox,
    FailureAlertPreference,
    ProjectAlertChannel,
    RecoveryAlertOutbox,
    RecoveryAlertPreference,
)

logger = logging.getLogger(__name__)
Status = FailureAlertOutbox.Status


def reserve_alert(counter, outbox, *, suppressed):
    """Called inside the producer transaction for a newly created idempotent parent."""
    rows = []
    groupable = isinstance(outbox, FailureAlertOutbox)
    if outbox.channel_kind == FANOUT:
        valid = eligible_channels(outbox.project)
        if isinstance(outbox, RecoveryAlertOutbox) and outbox.kind == "delivery_recovered":
            # Do not resolve PagerDuty without ordering circuit generations end to end.
            valid.discard("pagerduty")
        rows = list(ProjectAlertChannel.objects.filter(
            project_id=outbox.project_id, owner_id=outbox.owner_id, enabled=True, kind__in=valid,
        ).filter(Q(kind="email") | ~Q(ciphertext="")).values_list("kind", "revision"))
        if groupable:
            rows = [
                (kind, revision) for kind, revision in rows
                if kind != "email" or not group_failure_email(outbox, revision, fanout=True)
            ]
        available = bool(rows)
    else:
        available = bool(active_channel(outbox))
        if (available and groupable and outbox.channel_kind == "email"
                and group_failure_email(outbox, outbox.channel_revision)):
            available = False
    if not available:
        if outbox.status != Status.SUPPRESSED:
            outbox.status = Status.SUPPRESSED
            outbox.save(update_fields=["status"])
        return
    if not suppressed:
        counter.reserved_count += 1
        counter.save(update_fields=["reserved_count"])
    elif not reserve_paid_notification(counter, outbox):
        return
    if rows:
        field = "failure" if isinstance(outbox, FailureAlertOutbox) else "recovery"
        parent = {field: outbox}
        AlertChannelDelivery.objects.bulk_create([
            AlertChannelDelivery(**parent, channel_kind=kind, channel_revision=revision)
            for kind, revision in rows
        ])


def _authorize(delivery, parent, *, django_recovery=False):
    from .recovery_tasks import MAX_NOTICE_AGE, available
    from .tasks import go_terminal_alerts_enabled, owner_is_verified

    if parent.channel_kind != FANOUT or parent.status == Status.SUPPRESSED:
        return None
    recovery = isinstance(parent, RecoveryAlertOutbox)
    preference = (RecoveryAlertPreference if recovery else FailureAlertPreference)
    pref = preference.objects.select_related("owner", "project__account").filter(
        project=parent.project, enabled=True, owner=parent.owner,
    ).first()
    if (pref is None or not owner_is_verified(pref)
            or parent.recipient_email.casefold() != pref.owner.email.strip().casefold()):
        return None

    if recovery:
        if parent.django_notice_id is not None:
            from .django_recovery_dispatch import binding_is_current

            source_available = django_recovery and binding_is_current(parent, pref)
        else:
            source_available = not django_recovery and available(pref.project)
        if (not source_available or pref.enabled_at is None
                or parent.observed_at < pref.enabled_at
                or parent.observed_at < timezone.now() - MAX_NOTICE_AGE
                or not Endpoint.objects.filter(
                    pk=parent.destination_id, project=parent.project, is_active=True,
                ).exists()):
            return None
    elif (
        (parent.go_event_id and not go_terminal_alerts_enabled(parent.project))
        or (parent.event_id and is_muted(
            parent.project_id, parent.event.endpoint_id, parent.issue_http_status,
        ))
    ):
        return None

    if delivery.channel_kind not in eligible_channels(pref.project):
        return None
    return ProjectAlertChannel.objects.filter(
        project_id=parent.project_id, owner_id=parent.owner_id, kind=delivery.channel_kind,
        revision=delivery.channel_revision, enabled=True,
    ).filter(Q(kind="email") | ~Q(ciphertext="")).first()


def _aggregate(parent):
    """Activity counts logical alerts, not the number of recipients."""
    # Caller holds the logical parent row before touching a child delivery.
    field = "failure" if isinstance(parent, FailureAlertOutbox) else "recovery"
    filters = {field: parent}
    deliveries = AlertChannelDelivery.objects.filter(**filters)
    states = set(deliveries.values_list("status", flat=True))
    if states & {Status.PENDING, Status.SENDING}:
        return
    if Status.SENT in states:
        parent.status = Status.SENT
        parent.sent_at = deliveries.filter(status=Status.SENT).order_by("sent_at").first().sent_at
    elif Status.EXHAUSTED in states:
        parent.status = Status.EXHAUSTED
    else:
        parent.status = Status.SUPPRESSED
    parent.save(update_fields=["status", "sent_at"])


def _finish(delivery, parent, *, status, delay=None):
    delivery.status = status
    delivery.lease_id = None
    delivery.lease_until = None
    delivery.next_attempt_at = timezone.now() + timedelta(seconds=delay) if delay else None
    if status == Status.SENT:
        delivery.sent_at = timezone.now()
    delivery.save(update_fields=[
        "status", "lease_id", "lease_until", "next_attempt_at", "sent_at",
    ])
    _aggregate(parent)


def dispatch_due(*, recovery_project_id=None, django_recovery_project_id=None):
    """Reuse independent channel leases; existing beat calls remain Go-only."""
    if recovery_project_id is not None and django_recovery_project_id is not None:
        raise ValueError("Dispatch one recovery source at a time.")
    django_recovery = django_recovery_project_id is not None
    if django_recovery:
        recovery_project_id = django_recovery_project_id
    from .recovery_tasks import safe_recovery_message, send_recovery_email
    from .tasks import MAX_BATCH, MAX_SEND_ATTEMPTS, SEND_LEASE_SECONDS, _safe_message, _send_email

    now = timezone.now()
    due = Q(status=Status.PENDING) & (Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
    stale = Q(status=Status.SENDING) & (Q(lease_until__isnull=True) | Q(lease_until__lte=now))
    selection = (
        {
            "recovery__project_id": recovery_project_id,
            "recovery__django_notice__isnull": not django_recovery,
        }
        if recovery_project_id else {"failure__isnull": False}
    )
    ids = list(AlertChannelDelivery.objects.filter(due | stale, **selection)
               .order_by("created_at", "id").values_list("id", flat=True)[:MAX_BATCH])
    parent_model = RecoveryAlertOutbox if recovery_project_id else FailureAlertOutbox
    parent_fk = "recovery_id" if recovery_project_id else "failure_id"
    for delivery_id in ids:
        parent_id = AlertChannelDelivery.objects.filter(pk=delivery_id).values_list(
            parent_fk, flat=True,
        ).first()
        if parent_id is None:
            continue
        with transaction.atomic():
            # Parent first, consistent with global alert opt-out and cascading deletion.
            parent = parent_model.objects.select_for_update().filter(pk=parent_id).first()
            if parent is None:
                continue
            delivery = (
                AlertChannelDelivery.objects.select_for_update().filter(pk=delivery_id).first()
            )
            if delivery is None or delivery.status not in {Status.PENDING, Status.SENDING}:
                continue
            now = timezone.now()
            if (
                (delivery.status == Status.SENDING and delivery.lease_until
                 and delivery.lease_until > now)
                or delivery.next_attempt_at and delivery.next_attempt_at > now
            ):
                continue
            authorization = (
                _authorize(delivery, parent, django_recovery=True)
                if django_recovery else _authorize(delivery, parent)
            )
            if authorization is None:
                _finish(delivery, parent, status=Status.SUPPRESSED)
                continue
            if delivery.attempts >= MAX_SEND_ATTEMPTS:
                _finish(delivery, parent, status=Status.EXHAUSTED)
                continue
            claim = uuid.uuid4()
            delivery.status = Status.SENDING
            delivery.lease_id = claim
            delivery.lease_until = now + timedelta(seconds=SEND_LEASE_SECONDS)
            delivery.attempts += 1
            delivery.save(update_fields=["status", "lease_id", "lease_until", "attempts"])

        # No locks across network I/O; check current policy and revision again before delivery.
        try:
            parent.refresh_from_db()
        except type(parent).DoesNotExist:
            continue
        config = (
            _authorize(delivery, parent, django_recovery=True)
            if django_recovery else _authorize(delivery, parent)
        )
        if django_recovery and not AlertChannelDelivery.objects.filter(
            pk=delivery_id, status=Status.SENDING, lease_id=claim,
            lease_until__gt=timezone.now(),
        ).exists():
            continue
        status, delay = Status.SUPPRESSED, None
        if config is not None:
            try:
                if delivery.channel_kind == "email":
                    (send_recovery_email if recovery_project_id else _send_email)(parent)
                elif recovery_project_id:
                    send_configured_external(
                        parent, safe_recovery_message(parent), kind=parent.kind, config=config,
                    )
                else:
                    send_configured_external(
                        parent, _safe_message(parent), kind="delivery.failed", config=config,
                    )
                status = Status.SENT
            except (httpx.HTTPError, RuntimeError) as exc:
                logger.warning("Alert channel delivery deferred (%s)", type(exc).__name__)
                if delivery.attempts >= MAX_SEND_ATTEMPTS:
                    status = Status.EXHAUSTED
                else:
                    status = Status.PENDING
                    delay = (30, 120, 600, 3600)[min(delivery.attempts - 1, 3)]
        with transaction.atomic():
            parent = parent_model.objects.select_for_update().filter(pk=parent_id).first()
            if parent is None:
                continue
            current = AlertChannelDelivery.objects.select_for_update().filter(
                pk=delivery_id, lease_id=claim,
            ).first()
            if current is not None:
                _finish(current, parent, status=status, delay=delay)
