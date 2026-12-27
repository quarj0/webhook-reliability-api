"""Periodic reconciliation for first-party prepaid billing periods."""

from contextlib import suppress
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db import OperationalError, transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import BillingRecord, ProjectSubscription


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
            # New versioned purchased periods are reconciled by their
            # own exact source/target ledger, never reset to legacy quota.
            from apps.billing.custom_runtime import legacy_intake_allowed as custom_legacy_intake
            from apps.billing.event_plan_runtime import legacy_intake_allowed as event_legacy_intake

            if not (custom_legacy_intake(account_id) and event_legacy_intake(account_id)):
                continue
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


@shared_task(name="apps.billing.tasks.deliver_credit_hold_expiry_notices", time_limit=90)
def deliver_credit_hold_expiry_notices():
    from apps.billing.credit_hold_notices import dispatch_credit_hold_notices

    return dispatch_credit_hold_notices()


@shared_task(name="apps.billing.tasks.deliver_versioned_hold_expiry_notices", time_limit=90)
def deliver_versioned_hold_expiry_notices():
    from apps.billing.versioned_hold_notices import dispatch_versioned_hold_notices

    return dispatch_versioned_hold_notices()


@shared_task(name="apps.billing.tasks.advance_versioned_billing_lifecycle", time_limit=120)
def advance_versioned_billing_lifecycle():
    from apps.billing.versioned_lifecycle import run_versioned_billing_lifecycle

    return run_versioned_billing_lifecycle()
