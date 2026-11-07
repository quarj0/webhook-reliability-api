"""Local, project-scoped refund ticket screening; never contacts Paystack.

This is not approval for a refund. It only determines whether an owner may
submit a review request under the public billing and refund policy.
"""
from datetime import timedelta

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.controlplane.models import BillingRecord, BillingRefund
from apps.webhooks.models import Event


STANDARD = "unused_purchase"
EXCEPTIONS = frozenset({
    "duplicate_charge", "incorrect_charge", "service_incident", "legal_right",
    "partial_use", "outside_window",
})
REASONS = frozenset({STANDARD, *EXCEPTIONS})


def check_refund_request(*, project, reference, reason):
    """Validate a confirmed local charge using database records only; no provider calls."""
    if reason not in REASONS:
        raise ValidationError({"refund_reason": "Choose a supported refund reason."})
    record = BillingRecord.objects.filter(
        subscription__project=project,
        provider=BillingRecord.Provider.DIRECT,
        external_id=reference,
    ).first()
    if record is None:
        raise ValidationError({
            "payment_reference": "No matching payment in this project. Check the billing history."
        })
    if record.status != BillingRecord.Status.SUCCEEDED:
        raise ValidationError({
            "payment_reference": (
                "This payment is not recorded as successful. "
                "Check billing history or open a billing dispute if you were charged."
            )
        })
    if BillingRefund.objects.filter(
        billing_record=record,
        status__in=[
            BillingRefund.Status.PROCESSED,
            BillingRefund.Status.PENDING,
            BillingRefund.Status.PROCESSING,
            BillingRefund.Status.NEEDS_ATTENTION,
        ],
    ).exists():
        raise ValidationError({
            "payment_reference": "A refund has already been recorded for this payment."
        })

    within_window = timezone.now() <= record.occurred_at + timedelta(days=14)
    # Conservative: accepted/replayed events after purchase require human review.
    # A later plan purchase can make remaining credits impossible to attribute.
    used = Event.objects.filter(
        endpoint__project=project,
        created_at__gte=record.occurred_at,
    ).exists()
    if reason == STANDARD and record.plan_code not in ("flex", "team"):
        raise ValidationError({"refund_reason": "This is not a supported prepaid purchase."})
    if record.plan_code == "flex":
        later_purchase = BillingRecord.objects.filter(
            subscription=record.subscription,
            provider=BillingRecord.Provider.DIRECT,
            status=BillingRecord.Status.SUCCEEDED,
            occurred_at__gt=record.occurred_at,
        ).exclude(pk=record.pk).exists()
        credits_value = (record.subscription.metadata or {}).get("flex_credits", 0)
        try:
            credits = int(credits_value)
        except (TypeError, ValueError, OverflowError):
            credits = 0
        used = (
            used or later_purchase or record.credits_granted is None
            or credits < record.credits_granted
        )
    if reason == STANDARD and (not within_window or used):
        raise ValidationError({
            "refund_reason": (
                "The standard unused-purchase conditions could not be confirmed. "
                 "For a duplicate or incorrect charge, partially used purchase, "
                "older payment, service incident, or legal "
                "exception, choose that reason for human review. See the refund policy."
            )
        })
    return record
