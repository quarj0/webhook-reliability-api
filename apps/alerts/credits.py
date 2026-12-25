"""Separate prepaid notification credits; never mutate event-plan entitlements."""
from django.conf import settings
from django.db.models import Sum
from django.utils import timezone

from apps.billing.workspace_entitlements import plan_feature_available
from apps.controlplane.models import BillingRecord
from apps.webhooks.models import Project

from .entitlements import paid_alert_plan
from .models import (
    FailureAlertOutbox,
    FailureAlertRateWindow,
    NotificationCreditPack,
    NotificationCreditReservation,
    ProjectAlertPolicy,
    WorkspaceAlertAdmissionLock,
)

PLAN_CODE = "notification_credits"


def paid_admission_available():
    project = settings.HOOKSTRIDE_PAID_ALERTS_PER_PROJECT_HOUR
    workspace = settings.HOOKSTRIDE_PAID_ALERTS_PER_WORKSPACE_HOUR
    return type(project) is int and type(workspace) is int and 0 < project <= workspace <= 10000


def credit_offer():
    quantity = settings.HOOKSTRIDE_NOTIFICATION_PACK_QUANTITY
    amount = settings.HOOKSTRIDE_NOTIFICATION_PACK_AMOUNT_MINOR
    if (not paid_admission_available() or type(quantity) is not int
            or type(amount) is not int or not 0 < quantity <= 1_000_000
            or not 100 <= amount <= 1_000_000_000 or not settings.PAYSTACK_SECRET_KEY):
        return None
    return {"quantity": quantity, "amount_minor": amount, "currency": "GHS"}


def lock_credit_workspace(account_id):
    return WorkspaceAlertAdmissionLock.objects.select_for_update().get_or_create(
        account_id=account_id,
    )[0]


def available_packs(account_id):
    return NotificationCreditPack.objects.filter(
        record__subscription__project__account_id=account_id,
        record__status=BillingRecord.Status.SUCCEEDED, frozen=False, remaining__gt=0,
    )


def credit_snapshot(account_id):
    admitted = paid_alert_plan(account_id) and paid_admission_available()
    return {
        "balance": available_packs(account_id).aggregate(
            total=Sum("remaining", default=0),
        )["total"],
        "offer": (
            credit_offer()
            if admitted and plan_feature_available(account_id, "paid_notification_credits")
            else None
        ),
        "paid_admission_available": admitted,
        "project_hour_limit": (
            settings.HOOKSTRIDE_PAID_ALERTS_PER_PROJECT_HOUR if admitted else None
        ),
        "workspace_hour_limit": (
            settings.HOOKSTRIDE_PAID_ALERTS_PER_WORKSPACE_HOUR if admitted else None
        ),
    }


def settle_credit_pack(record):
    """Caller holds the verified charge row; the offer is snapshotted at checkout."""
    lock_credit_workspace(record.subscription.project.account_id)
    pack = NotificationCreditPack.objects.select_for_update().filter(record=record).first()
    if pack is None or pack.frozen:
        return "conflict"
    pack.remaining = pack.quantity
    pack.save(update_fields=["remaining"])
    record.status = BillingRecord.Status.SUCCEEDED
    record.occurred_at = timezone.now()
    record.save(update_fields=["status", "occurred_at"])
    return "succeeded"


def freeze_refunded_pack(record):
    """Freeze every unreserved credit from a confirmed refund, even if partial."""
    lock_credit_workspace(record.subscription.project.account_id)
    pack = NotificationCreditPack.objects.select_for_update().filter(record=record).first()
    if pack is None:
        return False, True
    spent = NotificationCreditReservation.objects.filter(pack=pack).exists()
    pack.remaining = 0
    pack.frozen = True
    pack.save(update_fields=["remaining", "frozen"])
    return True, spent


def reserve_paid_notification(counter, outbox):
    """Inside the producer transaction, after creating a unique suppressed outbox.
    
    The workspace admission lock is already held by locked_window. Tests never
    consume paid credits. A retry of an existing outbox cannot debit again.
    """
    if not paid_admission_available() or not ProjectAlertPolicy.objects.filter(
        project_id=counter.project_id, paid_alerts_enabled=True,
    ).exists():
        return False
    if counter.paid_reserved_count >= settings.HOOKSTRIDE_PAID_ALERTS_PER_PROJECT_HOUR:
        return False
    account_id = Project.objects.values_list("account_id", flat=True).get(pk=counter.project_id)
    if not paid_alert_plan(account_id):
        return False
    used = FailureAlertRateWindow.objects.filter(
        project__account_id=account_id, window_start=counter.window_start,
    ).aggregate(total=Sum("paid_reserved_count", default=0))["total"]
    if used >= settings.HOOKSTRIDE_PAID_ALERTS_PER_WORKSPACE_HOUR:
        return False
    pack = available_packs(account_id).select_for_update(of=("self",)).order_by(
        "record__created_at", "record_id",
    ).first()
    if pack is None:
        return False
    _, created = NotificationCreditReservation.objects.get_or_create(
        outbox_id=outbox.pk, defaults={"pack": pack, "project_id": counter.project_id},
    )
    if not created:
        return False
    pack.remaining -= 1
    pack.save(update_fields=["remaining"])
    counter.paid_reserved_count += 1
    counter.save(update_fields=["paid_reserved_count"])
    outbox.status = FailureAlertOutbox.Status.PENDING
    outbox.save(update_fields=["status"])
    return True
