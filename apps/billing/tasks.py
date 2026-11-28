"""Periodic reconciliation for first-party prepaid billing periods."""

from celery import shared_task
from django.conf import settings
from django.db import OperationalError, transaction
from django.utils import timezone

from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import ProjectSubscription


@shared_task(name="apps.controlplane.tasks.expire_direct_billing_periods")
def expire_direct_billing_periods():
    """Revoke direct paid quotas after the prepaid period."""
    now = timezone.now()
    expired = ProjectSubscription.objects.filter(
        provider=ProjectSubscription.Provider.DIRECT,
        status=ProjectSubscription.Status.ACTIVE,
        current_period_end__isnull=False,
        current_period_end__lte=now,
    ).values_list("pk", "project__account_id")[:500]
    count = 0
    for pk, account_id in expired:
        with transaction.atomic():
            lock_workspace(account_id)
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


@shared_task(
    bind=True,
    name="apps.billing.tasks.process_paystack_refund",
    autoretry_for=(ValueError, OperationalError),
    retry_backoff=True,
    retry_jitter=True,
    retry_kwargs={"max_retries": 8},
)
def process_paystack_refund(
    self, reference, refund_reference, amount_minor, currency
):
    """Verify refunds asynchronously, without processing sensitive webhook bodies in workers."""
    from apps.billing.refunds import reconcile_paystack_refund

    return reconcile_paystack_refund(
        reference=reference,
        refund_reference=refund_reference,
        amount_minor=amount_minor,
        currency=currency,
    )


@shared_task(name="apps.billing.tasks.renew_team_periods")
def renew_team_periods():
    from apps.billing.renewal import run_renewals

    return run_renewals()
