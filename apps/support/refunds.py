"""Policy-aware refund intake backed by confirmed local billing records.

This module never calls the payment processor. Refund approval and actual
payment reversals remain exclusively under human billing operations.
"""

from datetime import timedelta

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.controlplane.models import BillingRecord, BillingRefund
from apps.webhooks.models import Event

REASON_LABELS = {
    "unused": "Unused prepaid purchase",
    "duplicate": "Duplicate charge",
    "incorrect": "Incorrect charge",
    "service": "Service-related issue",
    "legal": "Legal entitlement",
    "other": "Other reason",
}

ACTIVE_REFUND_STATES = (
    BillingRefund.Status.PENDING,
    BillingRefund.Status.PROCESSING,
    BillingRefund.Status.NEEDS_ATTENTION,
    BillingRefund.Status.PROCESSED,
)


def confirmed_refund_payment(project, reference):
    """Lock and validate a Paystack direct charge belonging to this project.

    Must be called inside transaction.atomic(). No provider verify/refund calls.
    """
    record = (
        BillingRecord.objects.select_for_update()
        .filter(
            subscription__project=project,
            provider=BillingRecord.Provider.DIRECT,
            external_id=reference,
        )
        .first()
    )
    if record is None:
        raise ValidationError({
            "payment_reference": "No confirmed direct payment with this reference belongs to this project."
        })
    if record.status != BillingRecord.Status.SUCCEEDED:
        raise ValidationError({
            "payment_reference": (
                "This transaction is not recorded as a successful payment. "
                "If you were debited, use Billing discrepancy instead."
            )
        })
    if record.refunds.filter(status__in=ACTIVE_REFUND_STATES).exists():
        raise ValidationError({
            "payment_reference": (
                "A refund is already being handled for this payment. "
                "Contact billing support for a status update."
            )
        })
    return record


def refund_policy_review(record, reason):
    """Human review notes, not an eligibility verdict.

    The recorded checkout date is not necessarily the provider's settlement date,
    and aggregate event usage cannot safely be attributed to one Flex purchase.
    """
    recorded_age = timezone.now() - record.occurred_at
    outside_standard_window = recorded_age > timedelta(days=14)
    recent_usage = Event.objects.filter(
        endpoint__project=record.subscription.project,
        created_at__gte=record.occurred_at,
    ).exists()
    notes = [
        "Refund policy review required; no refund has been approved or initiated.",
        "Payment: confirmed successful in Hookstride billing records.",
        "Payment reference: " + record.external_id,
        "Plan: " + record.plan_code,
        "Amount (minor units): " + str(record.amount_minor) + " " + record.currency,
        "Checkout recorded at: " + record.occurred_at.isoformat(),
        "Reason: " + REASON_LABELS[reason],
        "Checkout recorded over 14 days ago: " + ("yes" if outside_standard_window else "no"),
        "Project event activity since checkout: " + ("yes" if recent_usage else "none recorded"),
        (
            "Manually verify processor settlement date, purchase-specific Team/Flex "
            "usage, duplicate/incorrect charges, disputes, and applicable legal rights. "
            "Project-wide event activity does not establish purchase-specific credit use."
        ),
    ]
    return "\n".join(notes)
