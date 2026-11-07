"""Refund ticket eligibility checks using verified local billing records only.

This module never calls the payment provider, changes billing or issues refunds.
The billing team retains responsibility for the policy exceptions and final review.
"""

from datetime import timedelta

from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.controlplane.models import AccountMembership, BillingRecord, BillingRefund
from apps.webhooks.models import Event

from .models import SupportTicket


REFUND_REASONS = (
    ("unused_purchase", "Unused prepaid purchase"),
    ("duplicate_charge", "Duplicate charge"),
    ("incorrect_charge", "Incorrect charge"),
    ("service_incident", "Technical service incident"),
    ("legal_rights", "Refund required by law"),
    ("other", "Other circumstances for review"),
)

IN_PROGRESS_REFUNDS = (
    BillingRefund.Status.PENDING,
    BillingRefund.Status.PROCESSING,
    BillingRefund.Status.NEEDS_ATTENTION,
    BillingRefund.Status.PROCESSED,
)


def verify_refund_ticket(user, project, reference, reason):
    """Return (verified payment, manual_review), inside the caller's transaction.

    A row lock on the payment serializes duplicate ticket submissions. A local
    successful status is written only after Paystack verification/reconciliation.
    """
    if not user.is_authenticated or project is None:
        raise PermissionDenied(
            "Sign in and select the billed project before requesting a refund."
        )
    membership = AccountMembership.objects.filter(
        account=project.account, user=user, is_active=True,
    ).only("role").first()
    if not membership or membership.role != AccountMembership.Role.OWNER:
        raise PermissionDenied("Only the workspace owner can request a payment refund.")

    payment = (
        BillingRecord.objects.select_for_update()
        .filter(
            subscription__project=project,
            provider=BillingRecord.Provider.DIRECT,
            external_id=reference,
        ).first()
    )
    if payment is None:
        raise ValidationError({
            "payment_reference": (
                "Payment not found for this project. Use a reference from its "
                "billing history. For an unrecognized charge, contact billing support."
            ),
        })
    if payment.status != BillingRecord.Status.SUCCEEDED:
        raise ValidationError({
            "payment_reference": (
                "This payment is not confirmed successful, so it cannot be "
                "submitted as a refund. If you were charged, report a billing "
                "discrepancy for investigation."
            ),
        })
    if BillingRefund.objects.filter(
        billing_record=payment, status__in=IN_PROGRESS_REFUNDS,
    ).exists():
        raise ValidationError({
            "payment_reference": (
                "A refund has already been recorded for this payment. "
                "Contact billing support if its status appears incorrect."
            ),
        })
    if SupportTicket.objects.filter(
        payment_record=payment,
        category=SupportTicket.Category.REFUND,
        status__in=(SupportTicket.Status.OPEN, SupportTicket.Status.IN_PROGRESS),
    ).exists():
        raise ValidationError({
            "payment_reference": (
                "A refund ticket is already open for this payment. "
                "Follow up on the existing request instead."
            ),
        })

    # Standard unused-purchase policy: within fourteen calendar days and
    # no events accepted or replayed after this payment settled. Cases with
    # partial use, other reasons, or older purchases go to manual review.
    within_window = (
        0 <= (timezone.localdate() - timezone.localtime(payment.occurred_at).date()).days <= 14
    )
    events_used = Event.objects.filter(
        endpoint__project=project, created_at__gte=payment.occurred_at,
    ).exists()
    missing_flex_snapshot = (
        payment.plan_code == "flex" and payment.credits_granted is None
    )
    manual_review = (
        reason != "unused_purchase" or not within_window
        or events_used or missing_flex_snapshot
    )
    return payment, manual_review
