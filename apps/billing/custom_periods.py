"""Exact workspace-paid Custom authority, not a manually inferred plan."""

import re
from datetime import timedelta

from django.db.models import F
from django.utils import timezone

from .models import CustomWorkspacePeriod


def _verified_rows(workspace_id):
    return CustomWorkspacePeriod.objects.filter(
        workspace_id=workspace_id,
        workspace__is_active=True,
        revoked_at__isnull=True,
        record__status="succeeded",
        record__provider_status="success",
        record__plan_code="custom",
        record__provider="direct",
        record__subscription__project__account_id=workspace_id,
        record__subscription__project__environment="production",
        quote__workspace_id=workspace_id,
        quote__project_id=F("record__subscription__project_id"),
        quote__intent__charge_id=F("record_id"),
        quote__intent__subscription_id=F("record__subscription_id"),
        payload_policy="payload-64kib-v1",
    ).select_related("contract", "record", "quote", "quote__policy", "quote__intent")


def _paid_terms_match(row):
    from .custom_checkout import digest, plan_snapshot, terms_for
    from .purchase_terms import PAYMENT_INTENT_PREFIX, is_billing_provider_reference, snapshot_plan

    quote = row.quote
    selection = quote.selection
    if not isinstance(selection, dict):
        return False
    try:
        immutable_match = quote.terms_digest == digest(
            terms_for(quote)
        ) and row.record.reserved_plan == snapshot_plan(plan_snapshot(quote))
    except KeyError, TypeError, ValueError, ArithmeticError:
        return False
    return bool(
        immutable_match
        and row.record.external_id.startswith(PAYMENT_INTENT_PREFIX)
        and is_billing_provider_reference(row.record.external_id)
        and quote.owner_identity
        and (quote.owner_id is None or quote.owner_identity == str(quote.owner_id))
        and quote.intent.owner_id == quote.owner_id
        and selection.get("catalog_revision") == quote.policy.catalog_revision
        and quote.issued_at <= quote.intent.created_at <= row.provider_paid_at < quote.expires_at
        and row.provider_paid_at <= row.verified_at
        and row.activation_deadline == row.verified_at + timedelta(minutes=15)
        and (row.record.amount_minor, row.record.currency) == (quote.amount_minor, quote.currency)
        and quote.intent.integration_identity == quote.policy.integration_identity
        and row.credit_units == selection.get("capacity_units")
        and row.project_limit == selection.get("workspace_projects")
        and row.retention_days == selection.get("retention_days")
        and row.delivery_capacity_per_second == selection.get("delivery_capacity_per_second")
        and row.payload_policy == selection.get("credit_unit_policy_id")
    )


def pending_custom_period(workspace_id):
    """Paid, but not a grant and not a running 30-day period."""
    row = (
        _verified_rows(workspace_id)
        .filter(
            contract__isnull=True,
            starts_at__isnull=True,
            ends_at__isnull=True,
            activation_digest="",
            verified_at__lte=timezone.now(),
        )
        .first()
    )
    return row if row and _paid_terms_match(row) else None


def active_custom_period(workspace_id, *, now=None):
    """Exact committed source authority, not evidence of final target admission."""
    now = now or timezone.now()
    row = (
        _verified_rows(workspace_id)
        .filter(
            starts_at__lte=now,
            ends_at__gt=now,
            activation_review_at__isnull=True,
            contract__workspace_id=workspace_id,
            contract__status="approved",
            contract__approved_at=F("starts_at"),
            contract__valid_from=F("starts_at"),
            contract__valid_until=F("ends_at"),
        )
        .first()
    )
    if row is None or not _paid_terms_match(row):
        return None
    if (
        row.ends_at != row.starts_at + timedelta(days=30)
        or not row.verified_at <= row.starts_at <= row.activation_deadline
        or not re.fullmatch(r"[a-f0-9]{64}", row.activation_digest)
        or row.contract.reference != f"self-service-custom:{row.quote_id}"
    ):
        return None
    return row


def paid_period_state(period, *, now=None):
    """A payment is not advertised as active without the final target witness."""
    now = now or timezone.now()
    if period.starts_at is not None and period.activation_review_at is None:
        try:
            from .custom_runtime import paid_period_runtime_ready
        except ImportError:
            pass
        else:
            if paid_period_runtime_ready(period) is True:
                return "succeeded"
    if period.activation_review_at is not None or period.activation_deadline <= now:
        return "activation_review_required"
    return "paid_pending_activation"


def custom_paid_receipt_status(record):
    row = active_custom_period(record.subscription.project.account_id) or pending_custom_period(
        record.subscription.project.account_id
    )
    if row is None or row.record_id != record.pk:
        historical = (
            _verified_rows(record.subscription.project.account_id)
            .filter(
                record=record,
                ends_at__lte=timezone.now(),
                contract__isnull=False,
                activation_review_at__isnull=True,
            )
            .first()
        )
        if (
            historical
            and _paid_terms_match(historical)
            and re.fullmatch(r"[a-f0-9]{64}", historical.activation_digest)
        ):
            # A source stamp alone cannot prove that a historical purchase
            # ever became usable. Keep the actual final target evidence.
            try:
                from .custom_runtime import paid_period_activation_confirmed
            except ImportError:
                return "activation_review_required"
            return (
                "succeeded"
                if paid_period_activation_confirmed(historical) is True
                else "activation_review_required"
            )
        return "review_required"
    return paid_period_state(row)


def legacy_event_purchase_allowed(workspace_id):
    """A historical Custom reservation never becomes a legacy balance by inference."""
    if not CustomWorkspacePeriod.objects.filter(workspace_id=workspace_id).exists():
        return True
    if (
        active_custom_period(workspace_id)
        or CustomWorkspacePeriod.objects.filter(
            workspace_id=workspace_id,
            starts_at__isnull=True,
            revoked_at__isnull=True,
        ).exists()
    ):
        return False
    # An expired or refunded period can still own funded delivery and source
    # reservations. Only the independent runtime reconciliation can release it.
    try:
        from .custom_runtime import legacy_purchase_allowed
    except ImportError:
        return False
    return legacy_purchase_allowed(workspace_id) is True
