"""Exact workspace-paid Custom authority, not a manually inferred plan."""

from datetime import timedelta

from django.db.models import F
from django.utils import timezone

from .models import CustomWorkspacePeriod


def active_custom_period(workspace_id, *, now=None):
    now = now or timezone.now()
    row = (
        CustomWorkspacePeriod.objects.filter(
            workspace_id=workspace_id,
            workspace__is_active=True,
            revoked_at__isnull=True,
            starts_at__lte=now,
            ends_at__gt=now,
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
            contract__workspace_id=workspace_id,
            contract__status="approved",
            contract__approved_at=F("starts_at"),
            contract__valid_from=F("starts_at"),
            contract__valid_until=F("ends_at"),
            payload_policy="payload-64kib-v1",
        )
        .select_related("contract", "record", "quote", "quote__policy", "quote__intent")
        .first()
    )
    if row is None:
        return None
    from .custom_checkout import digest, plan_snapshot, terms_for
    from .purchase_terms import PAYMENT_INTENT_PREFIX, is_billing_provider_reference, snapshot_plan

    quote = row.quote
    selection = quote.selection
    if not isinstance(selection, dict):
        return None
    try:
        immutable_match = quote.terms_digest == digest(
            terms_for(quote)
        ) and row.record.reserved_plan == snapshot_plan(plan_snapshot(quote))
    except KeyError, TypeError, ValueError, ArithmeticError:
        return None
    if (
        not immutable_match
        or not row.record.external_id.startswith(PAYMENT_INTENT_PREFIX)
        or not is_billing_provider_reference(row.record.external_id)
        or not quote.owner_identity
        or (quote.owner_id is not None and quote.owner_identity != str(quote.owner_id))
        or quote.intent.owner_id != quote.owner_id
        or selection.get("catalog_revision") != quote.policy.catalog_revision
        or row.ends_at != row.starts_at + timedelta(days=30)
        or row.starts_at != row.verified_at
        or not quote.issued_at <= quote.intent.created_at <= row.provider_paid_at < quote.expires_at
        or (row.record.amount_minor, row.record.currency) != (quote.amount_minor, quote.currency)
        or quote.intent.integration_identity != quote.policy.integration_identity
        or row.credit_units != selection.get("capacity_units")
        or row.project_limit != selection.get("workspace_projects")
        or row.retention_days != selection.get("retention_days")
        or row.delivery_capacity_per_second != selection.get("delivery_capacity_per_second")
        or row.payload_policy != selection.get("credit_unit_policy_id")
        or row.contract.reference != f"self-service-custom:{quote.pk}"
    ):
        return None
    return row


def legacy_event_purchase_allowed(workspace_id):
    """A historical Custom reservation never becomes a legacy balance by inference."""
    if not CustomWorkspacePeriod.objects.filter(workspace_id=workspace_id).exists():
        return True
    if active_custom_period(workspace_id):
        return False
    # An expired or refunded period can still own funded delivery and source
    # reservations. Only the independent runtime reconciliation can release it.
    try:
        from .custom_runtime import legacy_purchase_allowed
    except ImportError:
        return False
    return legacy_purchase_allowed(workspace_id) is True
