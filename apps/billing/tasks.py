"""Periodic reconciliation for first-party prepaid billing periods."""

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.controlplane.models import ProjectSubscription


@shared_task(name="apps.controlplane.tasks.expire_direct_billing_periods")
def expire_direct_billing_periods():
    """Revoke paid quotas after the prepaid period; never touch marketplace plans."""
    now = timezone.now()
    expired = ProjectSubscription.objects.filter(
        provider=ProjectSubscription.Provider.DIRECT,
        status=ProjectSubscription.Status.ACTIVE,
        current_period_end__isnull=False,
        current_period_end__lte=now,
    ).values_list("pk", flat=True)[:500]
    count = 0
    for pk in expired:
        with transaction.atomic():
            subscription = (
                ProjectSubscription.objects.select_for_update()
                .select_related("project")
                .get(pk=pk)
            )
            if (
                subscription.current_period_end
                and subscription.current_period_end <= now
            ):
                subscription.status = ProjectSubscription.Status.PAST_DUE
                subscription.save(update_fields=["status"])
                project = subscription.project
                project.monthly_event_quota = settings.CONTROL_DEFAULT_EVENT_QUOTA
                project.save(update_fields=["monthly_event_quota"])
                count += 1
    return count
