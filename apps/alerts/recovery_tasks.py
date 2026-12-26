"""Opt-in recovery notifications from the private, durable Go feed."""

import logging
import uuid
from datetime import timedelta

import httpx
from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.billing.workspace_entitlements import plan_feature_available
from apps.events import go_history
from apps.webhooks.models import Endpoint

from .channels import FANOUT, active_channel, channel_defaults, send_external
from .entitlements import paid_alert_plan
from .fanout_worker import dispatch_due, reserve_alert
from .issues import is_muted
from .models import (
    FailureAlertOutbox,
    FailureAlertPreference,
    RecoveryAlertOutbox,
    RecoveryAlertPreference,
)
from .policy import locked_window
from .tasks import (
    MAX_BATCH,
    MAX_SEND_ATTEMPTS,
    SEND_LEASE_SECONDS,
    go_terminal_alerts_enabled,
    owner_is_verified,
)
from .transport import require_email_acceptance

logger = logging.getLogger(__name__)
Status = FailureAlertOutbox.Status
KINDS = frozenset({"circuit_opened", "circuit_closed", "delivery_recovered", "terminal_failure"})
MAX_NOTICE_AGE = timedelta(hours=12)
PREFERENCE_BATCH_SIZE = 100


def _iter_preferences(preferences):
    """Bound each query without retaining a session cursor during alert work."""
    ordered = preferences.order_by("pk")
    after = None
    while True:
        page = ordered if after is None else ordered.filter(pk__gt=after)
        batch = list(page[:PREFERENCE_BATCH_SIZE])
        if not batch:
            return
        yield from batch
        after = batch[-1].pk


def plan_allows_recovery(project):
    return paid_alert_plan(project.account_id) and plan_feature_available(
        project.account_id, "advanced_recovery",
    )


def available(project):
    return (
        settings.GO_RECOVERY_ALERTS_ENABLED
        and go_history.uses_go_history(project)
        and plan_allows_recovery(project)
    )


def validate_page(value, project_id, after, now):
    if not isinstance(value, dict) or value.get("project") != str(project_id):
        raise go_history.GoHistoryUnavailable
    high_water = value.get("high_water")
    if type(high_water) is not int or not after <= high_water <= 2**63 - 1:
        raise go_history.GoHistoryUnavailable
    rows = value.get("results")
    if not isinstance(rows, list) or len(rows) > 100:
        raise go_history.GoHistoryUnavailable
    result = []
    for row in rows:
        try:
            sequence = row["sequence"]
            if type(sequence) is not int or not after < sequence <= high_water:
                raise ValueError
            destination = uuid.UUID(row["destination"])
            if str(destination) != row["destination"] or row["kind"] not in KINDS:
                raise ValueError
            event_id = None
            # New Go exposes its persisted transition generation. Old images
            # omit it; their sequence identity remains authoritative during
            # the rolling upgrade. A present malformed generation never falls
            # back to sequence-only processing.
            generation = row.get("generation")
            if "generation" in row and (
                type(generation) is not int or not 0 < generation <= 2**63 - 1
                or row["kind"] == "terminal_failure"
            ):
                raise ValueError
            if row["kind"] == "terminal_failure":
                event_id = uuid.UUID(row["event_id"])
                if str(event_id) != row["event_id"]:
                    raise ValueError
            elif row.get("event_id") is not None:
                raise ValueError
            http_status = row.get("http_status")
            if "http_status" in row and (row["kind"] != "terminal_failure"
                    or type(http_status) is not int or not 300 <= http_status <= 599):
                raise ValueError
            raw = row["observed_at"]
            if not isinstance(raw, str) or len(raw) > 64:
                raise ValueError
            observed = parse_datetime(raw)
            if (
                observed is None or not timezone.is_aware(observed)
                or observed > now + timedelta(minutes=5)
            ):
                raise ValueError
            result.append((
                sequence, destination, row["kind"], observed, event_id, generation, http_status,
            ))
            after = sequence
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
            raise go_history.GoHistoryUnavailable from None
    return result, high_water


def reconcile_preference(preference):
    if (
        not available(preference.project) or not preference.enabled
        or not owner_is_verified(preference)
    ):
        return
    after = preference.last_sequence
    value = go_history._read(preference.project, "recovery-notices/", {"after": after})
    rows, high_water = validate_page(value, preference.project_id, after, timezone.now())
    if not rows and high_water == after:
        return
    with transaction.atomic():
        current = (
            RecoveryAlertPreference.objects.select_for_update()
            .select_related("owner", "project__account").filter(pk=preference.pk).first()
        )
        if (current is None or not current.enabled or current.owner_id != preference.owner_id
                or current.enabled_at != preference.enabled_at or current.last_sequence != after
                or not available(current.project) or not owner_is_verified(current)):
            return
        now = timezone.now()
        destinations = set(Endpoint.objects.filter(
            project_id=current.project_id, is_active=True,
            id__in=[row[1] for row in rows],
        ).values_list("id", flat=True))
        counter = None
        for sequence, destination, kind, observed, _, generation, _ in rows:
            if sequence != current.last_sequence + 1:
                current.history_gap = True
            current.last_sequence = sequence
            if (kind in {"circuit_closed", "terminal_failure"} or destination not in destinations
                    or current.enabled_at is None or observed < current.enabled_at
                    or observed < now - MAX_NOTICE_AGE):
                continue
            if generation is not None:
                occurrence = RecoveryAlertOutbox.objects.filter(
                    project_id=current.project_id, destination_id=destination,
                    go_generation=generation,
                ).first()
                if occurrence is not None:
                    if occurrence.kind != kind:
                        # The source has exactly one transition per generation.
                        # A conflicting receipt is not a new alert or cursor.
                        raise go_history.GoHistoryUnavailable
                    continue
            if counter is None:
                counter, limit = locked_window(current.project_id)
            suppressed = counter.reserved_count >= limit
            outbox, created = RecoveryAlertOutbox.objects.get_or_create(
                project_id=current.project_id, sequence=sequence,
                defaults={
                    "owner": current.owner, "recipient_email": current.owner.email.strip(),
                    **channel_defaults(current.project_id, current.owner_id),
                    "destination_id": destination, "kind": kind, "observed_at": observed,
                    "go_generation": generation,
                    "status": Status.SUPPRESSED if suppressed else Status.PENDING,
                },
            )
            if created:
                reserve_alert(counter, outbox, suppressed=suppressed)
            elif (outbox.destination_id != destination or outbox.kind != kind
                    or outbox.go_generation not in (None, generation)):
                raise go_history.GoHistoryUnavailable
            elif generation is not None and outbox.go_generation is None:
                # A previously processed legacy sequence can be enriched from
                # its exact receipt without re-reserving or sending.
                outbox.go_generation = generation
                outbox.save(update_fields=["go_generation"])
        # A short page exhausts the retained snapshot. The committed high-water
        # mark exposes gaps even if every notice has already expired.
        if len(rows) < 100 and current.last_sequence < high_water:
            current.history_gap = True
            current.last_sequence = high_water
        # Outbox and cursor commit together; a worker crash cannot skip a notice.
        current.save(update_fields=["last_sequence", "history_gap"])


@shared_task(ignore_result=True)
def reconcile_recovery_alerts():
    if not settings.GO_RECOVERY_ALERTS_ENABLED:
        return
    preferences = RecoveryAlertPreference.objects.select_related(
        "owner", "project__account",
    ).filter(enabled=True, project__is_active=True, project__account__is_active=True)
    for pref in _iter_preferences(preferences):
        try:
            reconcile_preference(pref)
        except (go_history.GoHistoryUnavailable, httpx.HTTPError):
            logger.warning("Private recovery notification feed unavailable")


def safe_recovery_message(notice):
    origin = settings.HOOKSTRIDE_FRONTEND_ORIGIN.rstrip("/")
    if not origin.startswith("https://") or "@" in origin or "?" in origin:
        raise RuntimeError("recovery_alert_origin_unavailable")
    if notice.kind == "delivery_recovered":
        subject = "Hookstride: a delivery recovered"
        message = (
            "A recovery check received a successful response. Eligible queued deliveries "
            "can resume. This does not mean the entire backlog has drained."
        )
    else:
        subject = "Hookstride: a destination is temporarily unavailable"
        message = (
            "Repeated temporary receiver failures opened the circuit. Hookstride retains "
            "eligible queued deliveries and checks for recovery."
        )
    return {
        "from": settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM,
        "to": [notice.recipient_email],
        "subject": subject,
        "text": (
            message + "\n\n"
            f"Observed at: {notice.observed_at.isoformat()}\n"
            f"Review recovery: {origin}/dashboard/projects/{notice.project_id}"
            f"/destinations/{notice.destination_id}/health\n"
            f"Manage alerts: {origin}/dashboard/projects/{notice.project_id}/alerts\n"
        ),
    }


def send_recovery_email(notice):
    if not settings.RESEND_API_KEY or not (settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM):
        raise RuntimeError("email_not_configured")
    response = httpx.post(
        "https://api.resend.com/emails",
        headers={
            "Authorization": "Bearer " + settings.RESEND_API_KEY,
            "Idempotency-Key": "hookstride-recovery-" + str(notice.id),
        },
        json=safe_recovery_message(notice), timeout=10,
    )
    require_email_acceptance(response)


def suppress(notice):
    notice.status = Status.SUPPRESSED
    notice.lease_id = None
    notice.lease_until = None
    notice.next_attempt_at = None
    notice.save(update_fields=["status", "lease_id", "lease_until", "next_attempt_at"])


def _legacy_go_send_authorized(notice, preference, now):
    return (
        preference is not None
        and preference.enabled
        and available(preference.project)
        and preference.owner_id == notice.owner_id
        and owner_is_verified(preference)
        and notice.recipient_email.casefold() == preference.owner.email.strip().casefold()
        and active_channel(notice)
        and preference.enabled_at is not None
        and preference.enabled_at <= notice.observed_at
        and now - MAX_NOTICE_AGE <= notice.observed_at
        and Endpoint.objects.filter(
            pk=notice.destination_id, project_id=notice.project_id, is_active=True,
        ).exists()
    )


@shared_task(ignore_result=True)
def deliver_recovery_alerts():
    if not settings.GO_RECOVERY_ALERTS_ENABLED:
        return
    projects = RecoveryAlertPreference.objects.filter(
        enabled=True, project__is_active=True, project__account__is_active=True,
    ).select_related("project")
    for preference in _iter_preferences(projects):
        if go_history.uses_go_history(preference.project):
            _deliver_project_recovery_alerts(preference.project_id)


def _deliver_project_recovery_alerts(project_id):
    dispatch_due(recovery_project_id=project_id)
    now = timezone.now()
    due = Q(status=Status.PENDING) & (Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
    stale = Q(status=Status.SENDING) & (Q(lease_until__isnull=True) | Q(lease_until__lte=now))
    ids = list(RecoveryAlertOutbox.objects.filter(
        due | stale, project_id=project_id, django_notice__isnull=True,
    ).exclude(channel_kind=FANOUT)
               .order_by("created_at").values_list("id", flat=True)[:MAX_BATCH])
    for notice_id in ids:
        with transaction.atomic():
            # Lock preference before outbox, matching opt-out and reconciliation.
            pref = RecoveryAlertPreference.objects.select_for_update().select_related(
                "owner", "project__account",
            ).filter(project_id=project_id).first()
            notice = RecoveryAlertOutbox.objects.select_for_update().filter(pk=notice_id).first()
            if notice is None or notice.status not in (Status.PENDING, Status.SENDING):
                continue
            now = timezone.now()
            if notice.status == Status.SENDING and notice.lease_until and notice.lease_until > now:
                continue
            if notice.next_attempt_at and notice.next_attempt_at > now:
                continue
            if not _legacy_go_send_authorized(notice, pref, now):
                suppress(notice)
                continue
            if notice.attempts >= MAX_SEND_ATTEMPTS:
                notice.status = Status.EXHAUSTED
                notice.lease_id = None
                notice.lease_until = None
                notice.next_attempt_at = None
                notice.save(update_fields=["status", "lease_id", "lease_until", "next_attempt_at"])
                continue
            claim = uuid.uuid4()
            notice.status = Status.SENDING
            notice.lease_id = claim
            notice.lease_until = now + timedelta(seconds=SEND_LEASE_SECONDS)
            notice.attempts += 1
            notice.save(update_fields=["status", "lease_id", "lease_until", "attempts"])
        # Recheck current opt-in and a still-live claim before provider I/O.
        # A delayed previous claimant must not send after a lease replacement.
        pref = RecoveryAlertPreference.objects.select_related("owner", "project__account").filter(
            project_id=project_id,
        ).first()
        if not _legacy_go_send_authorized(notice, pref, timezone.now()):
            with transaction.atomic():
                current = RecoveryAlertOutbox.objects.select_for_update().filter(
                    pk=notice_id, status=Status.SENDING, lease_id=claim,
                ).first()
                if current is not None:
                    suppress(current)
            continue
        if not RecoveryAlertOutbox.objects.filter(
            pk=notice_id, status=Status.SENDING, lease_id=claim,
            lease_until__gt=timezone.now(),
        ).exists():
            continue
        try:
            if notice.channel_kind == "email":
                send_recovery_email(notice)
            else:
                send_external(notice, safe_recovery_message(notice), kind=notice.kind)
            sent = True
        except (httpx.HTTPError, RuntimeError):
            sent = False
            logger.warning("Recovery notification deferred")
        with transaction.atomic():
            current = RecoveryAlertOutbox.objects.select_for_update().filter(
                pk=notice_id, lease_id=claim,
            ).first()
            if current is None:
                continue
            current.lease_id = None
            current.lease_until = None
            current.next_attempt_at = None
            if sent:
                current.status = Status.SENT
                current.sent_at = timezone.now()
            elif current.attempts >= MAX_SEND_ATTEMPTS:
                current.status = Status.EXHAUSTED
            else:
                current.status = Status.PENDING
                delay = (30, 120, 600, 3600)[min(current.attempts - 1, 3)]
                current.next_attempt_at = timezone.now() + timedelta(seconds=delay)
            current.save(update_fields=[
                "status", "lease_id", "lease_until", "sent_at", "next_attempt_at",
            ])


def reconcile_terminal_preference(preference):
    if not go_terminal_alerts_enabled(preference.project) or not owner_is_verified(preference):
        return
    cursor = preference.go_last_sequence
    value = go_history._read(preference.project, "recovery-notices/", {"after": cursor})
    rows, high_water = validate_page(value, preference.project_id, cursor, timezone.now())
    if not rows and high_water == cursor:
        return

    with transaction.atomic():
        current = (
            FailureAlertPreference.objects.select_for_update()
            .select_related("owner", "project__account").filter(pk=preference.pk).first()
        )
        if (
            current is None or not current.enabled or current.owner_id != preference.owner_id
            or current.updated_at != preference.updated_at or current.go_last_sequence != cursor
            or not go_terminal_alerts_enabled(current.project) or not owner_is_verified(current)
        ):
            return
        now = timezone.now()
        eligible_destinations = set(Endpoint.objects.filter(
            project_id=current.project_id, is_active=True,
            id__in=[destination for _, destination, _, _, event_id, _, _ in rows if event_id],
        ).values_list("id", flat=True))
        counter = None
        for sequence, destination, _, observed, event_id, _, http_status in rows:
            if sequence != current.go_last_sequence + 1:
                current.go_history_gap = True
            current.go_last_sequence = sequence
            if (
                event_id is None or destination not in eligible_destinations
                or observed < max(current.updated_at, now - MAX_NOTICE_AGE)
            ):
                continue
            muted = is_muted(current.project_id, destination, http_status)
            if not muted:
                if counter is None:
                    counter, limit = locked_window(current.project_id)
                suppressed = counter.reserved_count >= limit
            else:
                suppressed = True
            outbox, created = FailureAlertOutbox.objects.get_or_create(
                project_id=current.project_id, go_event_id=event_id,
                defaults={
                    "owner": current.owner, "recipient_email": current.owner.email.strip(),
                    "go_destination_id": destination, "go_issue_http_status": http_status,
                    **channel_defaults(current.project_id, current.owner_id),
                    "status": Status.SUPPRESSED if suppressed else Status.PENDING,
                },
            )
            if created and not muted:
                reserve_alert(counter, outbox, suppressed=suppressed)
        if len(rows) < 100 and current.go_last_sequence < high_water:
            current.go_history_gap = True
            current.go_last_sequence = high_water
        current.save(update_fields=["go_last_sequence", "go_history_gap"])


@shared_task(ignore_result=True)
def reconcile_go_terminal_failures():
    if not settings.GO_TERMINAL_ALERTS_ENABLED:
        return
    preferences = FailureAlertPreference.objects.select_related("owner", "project__account").filter(
        enabled=True, project__is_active=True, project__account__is_active=True,
    )
    for preference in _iter_preferences(preferences):
        try:
            reconcile_terminal_preference(preference)
        except (go_history.GoHistoryUnavailable, httpx.HTTPError):
            logger.warning("Private terminal failure notification feed unavailable")
