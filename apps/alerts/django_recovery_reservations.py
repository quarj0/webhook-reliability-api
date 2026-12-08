"""Dormant reservation for a signed Django recovery; never sends or schedules."""

from django.db import transaction
from django.utils import timezone

from apps.webhooks.models import Endpoint

from .channels import channel_defaults
from .fanout_worker import reserve_alert
from .django_recovery_observations import owns_django_recovery_feed
from .models import (
    DjangoDestinationRecoveryNotice,
    DjangoRecoveryAuthority,
    FailureAlertOutbox,
    RecoveryAlertOutbox,
    RecoveryAlertPreference,
)
from .policy import locked_window
from .recovery_tasks import MAX_NOTICE_AGE, plan_allows_recovery
from .tasks import owner_is_verified


def reserve_django_recovery(notice_id):
    """Reserve one logical recovery with normal included quota and channel rules.

    The internal rehearsal can invoke this; nothing calls it from an API or beat.
    The separate Go feed and its cursor are never involved.
    """
    source_project = DjangoDestinationRecoveryNotice.objects.filter(pk=notice_id).values_list(
        "destination__project_id", flat=True,
    ).first()
    if source_project is None:
        return None
    with transaction.atomic():
        preference = RecoveryAlertPreference.objects.select_for_update(of=("self",)).select_related(
            "owner", "project__account",
        ).filter(project_id=source_project, enabled=True, enabled_at__isnull=False).first()
        if (
            preference is None or not owns_django_recovery_feed(preference.project_id)
            or not plan_allows_recovery(preference.project)
            or not owner_is_verified(preference)
        ):
            return None
        authority = DjangoRecoveryAuthority.objects.select_for_update(of=("self",)).filter(
            project_id=source_project, enabled=True,
            project__is_active=True, project__account__is_active=True,
        ).first()
        if authority is None:
            return None
        now = timezone.now()
        notice = DjangoDestinationRecoveryNotice.objects.filter(
            pk=notice_id, destination__project_id=source_project,
            authority_generation=authority.generation,
            kind=DjangoDestinationRecoveryNotice.Kind.DELIVERY_RECOVERED,
            observed_at__gte=max(preference.enabled_at, now - MAX_NOTICE_AGE),
            observed_at__lte=now,
        ).first()
        if notice is None:
            return None
        current_endpoint = Endpoint.objects.select_for_update(of=("self",), no_key=True).filter(
            pk=notice.destination_id, project_id=source_project,
            updated_at=notice.destination_version, is_active=True,
        )
        if not current_endpoint.exists():
            return None
        # The route is protected against edits and the notice might cascade if
        # its source attempt was pruned. Acquire the row before inserting its FK.
        notice = DjangoDestinationRecoveryNotice.objects.select_for_update().filter(
            pk=notice_id,
        ).first()
        if notice is None:
            return None
        current = RecoveryAlertOutbox.objects.filter(django_notice=notice).first()
        if current is not None:
            return current.pk
        counter, limit = locked_window(source_project)
        suppressed = counter.reserved_count >= limit
        outbox = RecoveryAlertOutbox.objects.create(
            django_notice=notice, project_id=source_project, owner=preference.owner,
            recipient_email=preference.owner.email.strip(), destination_id=notice.destination_id,
            kind="delivery_recovered", observed_at=notice.observed_at,
            status=(
                FailureAlertOutbox.Status.SUPPRESSED
                if suppressed else FailureAlertOutbox.Status.PENDING
            ),
            **channel_defaults(source_project, preference.owner_id),
        )
        # Do not spend prepaid notification credits until this source has a
        # production delivery path and explicit approved commercial semantics.
        if not suppressed:
            reserve_alert(counter, outbox, suppressed=False)
        return outbox.pk
