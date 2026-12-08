"""Explicitly callable, unregistered Django recovery batch and retention helpers."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone


from .django_recovery_reservations import reserve_django_recovery
from .fanout_worker import dispatch_due
from .django_recovery_observations import owns_django_recovery_feed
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
    if (not owns_django_recovery_feed(preference.project_id)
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


def _reserve_batch(project_id, *, after, generation=None):
    """Consider one batch without I/O. All reservations recheck locked authority."""
    pref = RecoveryAlertPreference.objects.select_related("owner", "project__account").filter(
        project_id=project_id, enabled=True, enabled_at__isnull=False,
    ).first()
    if (pref is None or not owns_django_recovery_feed(pref.project_id)
            or not plan_allows_recovery(pref.project) or not owner_is_verified(pref)
            or not ProjectAlertChannelMode.objects.filter(project_id=project_id).exists()):
        return after, False
    authorities = DjangoRecoveryAuthority.objects.filter(project_id=project_id, enabled=True)
    if generation is not None:
        authorities = authorities.filter(generation=generation)
    authority = authorities.first()
    if authority is None:
        return after, False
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
    return (candidates[-1] if candidates else after), True


def run_django_recovery_batch(project_id, *, after=0):
    """Explicit fixture/manual fan-out helper; no automatic callers."""
    if not isinstance(after, int) or isinstance(after, bool) or after < 0:
        raise ValueError("An unsigned observation cursor is required.")
    cursor, eligible = _reserve_batch(project_id, after=after)
    if eligible:
        dispatch_due(django_recovery_project_id=project_id)
    return cursor


def reserve_django_recovery_poll(project_id, *, expected_generation=None):
    """Checkpoint one privately enrolled project, without sending notifications.

    Observation inserts hold the same authority row lock, so visible notice IDs
    for this project and generation cannot overtake a still-uncommitted insert.
    Advance only after reservations return; a crash can retraverse the same batch
    safely because each source notice has a unique logical outbox row.
    """
    authorities = DjangoRecoveryAuthority.objects.filter(
        project_id=project_id, enabled=True,
        project__is_active=True, project__account__is_active=True,
    )
    if expected_generation is not None:
        authorities = authorities.filter(generation=expected_generation)
    authority = authorities.first()
    if authority is None:
        return None
    generation = authority.generation
    after = (
        authority.reservation_cursor
        if authority.reservation_generation == generation else 0
    )
    cursor, eligible = _reserve_batch(project_id, after=after, generation=generation)
    if not eligible:
        return None
    # A stale generation must not overwrite the new owner's progress. A slower
    # poll of the same generation must not move an already advanced cursor back.
    DjangoRecoveryAuthority.objects.filter(
        project_id=project_id, enabled=True, generation=generation,
    ).filter(
        ~Q(reservation_generation=generation) | Q(reservation_cursor__lt=cursor),
    ).update(reservation_generation=generation, reservation_cursor=cursor)
    return DjangoRecoveryAuthority.objects.filter(
        project_id=project_id, enabled=True,
        generation=generation, reservation_generation=generation,
    ).values_list("reservation_cursor", flat=True).first()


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
