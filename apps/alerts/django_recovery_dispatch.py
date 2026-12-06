"""Explicitly callable, unregistered Django recovery batch and retention helpers."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from apps.events.go_history import uses_go_history

from .django_recovery_reservations import reserve_django_recovery
from .fanout_worker import dispatch_due
from .models import (
    AlertChannelDelivery,
    DjangoDestinationRecoveryNotice,
    DjangoRecoveryAuthority,
    FailureAlertOutbox,
    ProjectAlertChannelMode,
    RecoveryAlertOutbox,
    RecoveryAlertPreference,
)
from .recovery_tasks import MAX_NOTICE_AGE, plan_allows_recovery
from .tasks import MAX_BATCH, owner_is_verified

NOTICE_RETENTION = timedelta(days=7)


def binding_is_current(outbox, preference):
    """Recheck plan, source generation and receiver revision before send."""
    if (uses_go_history(preference.project)
            or not plan_allows_recovery(preference.project)
            or not ProjectAlertChannelMode.objects.filter(project_id=outbox.project_id).exists()):
        return False
    notice = DjangoDestinationRecoveryNotice.objects.select_related("destination").filter(
        pk=outbox.django_notice_id, destination_id=outbox.destination_id,
        destination__project_id=outbox.project_id, destination__is_active=True,
        kind=DjangoDestinationRecoveryNotice.Kind.DELIVERY_RECOVERED,
    ).first()
    if (notice is None or notice.destination.updated_at != notice.destination_version
            or notice.authority_generation is None
            or notice.observed_at != outbox.observed_at):
        return False
    return DjangoRecoveryAuthority.objects.filter(
        project_id=outbox.project_id, enabled=True, generation=notice.authority_generation,
    ).exists()


def run_django_recovery_batch(project_id, *, after=0):
    """Reserve and reconcile one project's bounded fan-out batch, if explicitly called.

    No scheduler/Task registration, deployment hook, or opt-in endpoint calls this.
    The caller owns cursor progression. The old selected-channel mode stays dormant.
    """
    if (not isinstance(after, int) or isinstance(after, bool) or after < 0):
        raise ValueError("An unsigned observation cursor is required.")
    pref = RecoveryAlertPreference.objects.select_related("owner", "project__account").filter(
        project_id=project_id, enabled=True, enabled_at__isnull=False,
    ).first()
    if (pref is None or uses_go_history(pref.project)
            or not plan_allows_recovery(pref.project) or not owner_is_verified(pref)
            or not ProjectAlertChannelMode.objects.filter(project_id=project_id).exists()):
        return after
    authority = DjangoRecoveryAuthority.objects.filter(project_id=project_id, enabled=True).first()
    if authority is None:
        return after
    now = timezone.now()
    candidates = list(DjangoDestinationRecoveryNotice.objects.filter(
        pk__gt=after, destination__project_id=project_id,
        destination__is_active=True, authority_generation=authority.generation,
        recoveryalertoutbox__isnull=True,
        kind=DjangoDestinationRecoveryNotice.Kind.DELIVERY_RECOVERED,
        observed_at__gte=max(pref.enabled_at, now - MAX_NOTICE_AGE), observed_at__lte=now,
    ).order_by("pk").values_list("pk", flat=True)[:MAX_BATCH])
    for notice_id in candidates:
        reserve_django_recovery(notice_id)
    dispatch_due(django_recovery_project_id=project_id)
    return candidates[-1] if candidates else after


def prune_django_recovery_notice_batch(*, now=None):
    """Remove one bounded batch past retention, except work with a live send lease.

    Notices over the retention horizon cannot pass the much shorter send-age
    gate, even if dispatch races this cleanup.
    """
    if now is None:
        now = timezone.now()
    live = {"status": FailureAlertOutbox.Status.SENDING, "lease_until__gt": now}
    parents = RecoveryAlertOutbox.objects.filter(django_notice_id=OuterRef("pk"), **live)
    children = AlertChannelDelivery.objects.filter(
        recovery__django_notice_id=OuterRef("pk"), **live,
    )
    with transaction.atomic():
        ids = list(DjangoDestinationRecoveryNotice.objects.filter(
            ~Exists(parents), ~Exists(children), observed_at__lt=now - NOTICE_RETENTION,
        ).order_by("observed_at", "pk").select_for_update(
            of=("self",), skip_locked=True,
        ).values_list("pk", flat=True)[:MAX_BATCH])
        DjangoDestinationRecoveryNotice.objects.filter(pk__in=ids).delete()
        return len(ids)
