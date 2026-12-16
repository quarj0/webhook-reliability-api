"""Periodic reconciliation for first-party prepaid billing periods."""

from contextlib import suppress
from datetime import timedelta
import logging
from uuid import UUID

from celery import shared_task
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import OperationalError, transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import BillingRecord, ProjectSubscription

logger = logging.getLogger(__name__)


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
                subscription.status == ProjectSubscription.Status.ACTIVE
                and subscription.current_period_end
                and subscription.current_period_end <= now
            ):
                project = subscription.project
                if subscription.plan_code == "team":
                    subscription.metadata = {
                        **(subscription.metadata or {}),
                        "team_purchased_quota": project.monthly_event_quota,
                    }
                subscription.status = ProjectSubscription.Status.PAST_DUE
                subscription.save(update_fields=["status", "metadata"])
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


@shared_task(name="apps.billing.tasks.reconcile_unresolved_payments", time_limit=180)
def reconcile_unresolved_payments():
    """Verify reserved manual references without ever initiating a charge."""
    from apps.billing.renewal import PREFIX
    from apps.billing.views import _reconcile_verified_payment

    if not settings.PAYSTACK_SECRET_KEY:
        return 0
    now = timezone.now()
    unresolved = BillingRecord.objects.filter(
        provider=BillingRecord.Provider.DIRECT,
    ).exclude(external_id__startswith=PREFIX).filter(
        Q(status__in=[BillingRecord.Status.UNVERIFIED, BillingRecord.Status.PENDING])
        | Q(status=BillingRecord.Status.FAILED, provider_status=""),
    ).filter(Q(next_verification_at__isnull=True) | Q(next_verification_at__lte=now))
    # Rotate through references, even during an outage; no row lock is held
    # across provider I/O. Conditional claims prevent concurrent sweep duplication.
    rows = list(unresolved.order_by(
        F("next_verification_at").asc(nulls_first=True), "created_at", "pk",
    ).values_list("pk", "external_id")[:10])
    checked = 0
    for pk, reference in rows:
        if not unresolved.filter(pk=pk).update(
            next_verification_at=timezone.now() + timedelta(minutes=5),
        ):
            continue
        # Transport/verification uncertainty is not a payment failure.
        with suppress(ValueError):
            _reconcile_verified_payment(reference)
        checked += 1
    return checked


@shared_task(
    name="apps.billing.tasks.auto_commission_go_fleet",
    time_limit=900,
    soft_time_limit=840,
)
def auto_commission_go_fleet():
    """Automatically reconcile every active workspace against the pinned Go target."""
    target_id = (settings.GO_FLEET_TARGET_ID or "").strip()
    if not target_id:
        logger.error(
            "Go fleet auto-commission blocked: HOOKSTRIDE_GO_FLEET_TARGET_ID is not configured."
        )
        return {"status": "blocked", "missing": ["HOOKSTRIDE_GO_FLEET_TARGET_ID"]}
    try:
        target_id = str(UUID(target_id))
    except ValueError:
        logger.error("Go fleet auto-commission blocked: target identity is not a UUID.")
        return {"status": "blocked", "invalid": ["HOOKSTRIDE_GO_FLEET_TARGET_ID"]}
    try:
        call_command(
            "commission_go_fleet",
            "--apply",
            "--expected-target-id",
            target_id,
        )
    except CommandError as exc:
        # Beat retries on the next interval. The command reports missing secrets,
        # authority guards, undrained workspaces and historical ownership conflicts.
        logger.warning("Go fleet auto-commission blocked: %s", exc)
        return {"status": "blocked", "reason": str(exc)}
    logger.info("Go fleet auto-commission reconciliation completed.")
    return {"status": "completed"}
