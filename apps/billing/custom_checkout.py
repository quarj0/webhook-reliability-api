"""Self-service Custom quote/payment authority; no checkout before verified readiness."""

import hashlib
import json
import re
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext

from django.conf import settings
from django.core import signing
from django.db import connection
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from apps.billing.capacity_quote_api import _scope
from apps.billing.custom_periods import active_custom_period
from apps.billing.go_escrow_balances import outstanding_flex_credits
from apps.billing.models import (
    CustomCheckoutPolicy,
    CustomCheckoutQuote,
    CustomWorkspacePeriod,
    WorkspaceEnterpriseContract,
    WorkspaceGoAllocation,
)
from apps.billing.pricing_preview_api import (
    PRICING_SALT,
    PRICING_SCHEMA_VERSION,
    PricingSelection,
    _pricing_response,
    pricing_catalog_revision,
)
from apps.billing.purchase_terms import (
    PAYMENT_INTENT_PREFIX,
    is_billing_provider_reference,
    snapshot_plan,
)
from apps.billing.renewal import checkout_integration_identity, clear_renewal
from apps.billing.usd_fx import FX_NAME
from apps.billing.usd_pricing import MAX_GATEWAY_AMOUNT_MINOR
from apps.billing.workspace_entitlements import active_paid_subscriptions, lock_workspace
from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    BillingRefund,
    ProjectSubscription,
)

HASH = re.compile(r"[a-f0-9]{64}")
WINDOW = timedelta(minutes=10)
PERIOD = timedelta(days=30)


def digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def checkout_runtime_ready(project, policy, selection):
    # A separately reviewed runtime implementation must validate exact local
    # commissioned source/target capacity and old-grant settlement evidence.
    # Do not accept a setting, quote flag, or manually asserted workspace switch.
    try:
        from apps.billing.custom_runtime import checkout_runtime_ready as runtime_ready
    except ImportError:
        return False
    return runtime_ready(project, policy, selection) is True


def current_policy(now, *, lock=False):
    rows = CustomCheckoutPolicy.objects.filter(
        approved_at__lte=now,
        effective_from__lte=now,
    ).order_by("-revision")
    policy = (rows.select_for_update() if lock else rows).first()
    if (
        policy is None
        or policy.revoked_at is not None
        or policy.effective_until <= now
        or policy.catalog_revision != pricing_catalog_revision()
        or policy.integration_identity != checkout_integration_identity()
        or not HASH.fullmatch(policy.integration_identity)
        or not HASH.fullmatch(policy.runtime_manifest_digest)
        or policy.settlement_currency != "GHS"
        or policy.fx_source != FX_NAME
        or policy.tax_mode != "included_as_quoted"
        or not policy.approval_reference.strip()
        or not policy.terms_version.strip()
    ):
        return None
    return policy


def decode_preview(token, project, actor, now):
    try:
        signed = signing.loads(token, salt=PRICING_SALT)
    except signing.BadSignature, TypeError, ValueError:
        raise NotFound() from None
    if not isinstance(signed, dict) or signed.get("scope") != _scope(project, actor):
        raise NotFound()
    if (
        signed.get("version") != PRICING_SCHEMA_VERSION
        or signed.get("revision") != pricing_catalog_revision()
        or type(signed.get("expires")) is not int
        or signed["expires"] <= now.timestamp()
    ):
        raise ValidationError("Custom pricing preview changed or expired. Refresh pricing.")
    selection = PricingSelection(data=signed.get("selection"))
    selection.is_valid(raise_exception=True)
    if selection.validated_data["plan"] != "custom":
        raise ValidationError("Choose Custom for this checkout.")
    try:
        result = _pricing_response(selection.validated_data)
        result.pop("payment_available", None)
        result.pop("commercial_review_required", None)
    except ValueError:
        raise ValidationError("This configuration requires a commercial quote.") from None
    return result, datetime.fromtimestamp(signed["expires"], tz=now.tzinfo)


def priced_amount(usd_cents, observation, now):
    rate = observation.ghs_per_usd
    if (
        type(usd_cents) is not int
        or usd_cents < 10000
        or not isinstance(rate, Decimal)
        or not rate.is_finite()
        or not Decimal("0.01") <= rate <= Decimal("1000")
        or rate.as_tuple().exponent < -12
        or observation.observed_at.utcoffset() is None
        or not timedelta(0) <= now - observation.observed_at <= timedelta(hours=36)
    ):
        raise ValueError("Unavailable approved settlement observation.")
    with localcontext(prec=40):
        result = int((Decimal(usd_cents) * rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if not 100 <= result <= MAX_GATEWAY_AMOUNT_MINOR:
        raise ValueError("Amount outside settlement bounds.")
    return result


def terms_for(quote):
    return {
        "workspace": str(quote.workspace_id),
        "project": str(quote.project_id),
        "owner": quote.owner_identity,
        "policy_id": str(quote.policy_id),
        "terms_version": quote.policy.terms_version,
        "catalog_revision": quote.policy.catalog_revision,
        "selection": quote.selection,
        "amount_usd_cents": quote.amount_usd_cents,
        "amount_minor": quote.amount_minor,
        "currency": quote.currency,
        "fx_source": quote.policy.fx_source,
        "fx_ghs_per_usd": format(quote.fx_ghs_per_usd.quantize(Decimal("0.000000000001")), "f"),
        "fx_observed_at": quote.fx_observed_at.isoformat(),
        "tax_mode": quote.policy.tax_mode,
        "expires_at": quote.expires_at.isoformat(),
        "auto_renew": False,
    }


def plan_snapshot(quote):
    return {
        "amount_minor": quote.amount_minor,
        "currency": quote.currency,
        "billing_kind": "period",
        "monthly_event_quota": quote.selection["capacity_units"],
        "credits_per_purchase": None,
    }


def eligible_workspace(project, now):
    workspace_id = project.account_id
    if (
        getattr(project, "subscription", None) is None
        or project.subscription.provider
        not in (
            ProjectSubscription.Provider.DIRECT,
            ProjectSubscription.Provider.MANUAL,
        )
        or active_custom_period(workspace_id, now=now)
        or active_paid_subscriptions(workspace_id, now=now).filter(plan_code="team").exists()
        or WorkspaceGoAllocation.objects.filter(
            workspace_id=workspace_id,
            consumed__isnull=True,
        ).exists()
    ):
        return False
    prior_flex = ProjectSubscription.objects.filter(
        project__account_id=workspace_id,
        plan_code="flex",
        project__environment="production",
    )
    if any(
        outstanding_flex_credits(row.pk) or int((row.metadata or {}).get("flex_credits", 0)) > 0
        for row in prior_flex
    ):
        return False
    prior_contract = WorkspaceEnterpriseContract.objects.filter(
        workspace_id=workspace_id,
        status=WorkspaceEnterpriseContract.Status.APPROVED,
    ).first()
    return prior_contract is None or (
        prior_contract.valid_until <= now
        and CustomWorkspacePeriod.objects.filter(
            contract=prior_contract,
            workspace_id=workspace_id,
            ends_at__lte=now,
        ).exists()
    )


def payable(project, policy, selection, now):
    return bool(
        connection.vendor == "postgresql"
        and not settings.HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED
        and policy is not None
        and eligible_workspace(project, now)
        and checkout_runtime_ready(project, policy, selection)
    )


def anchor(record):
    """Exact immutable quote/receipt proof and original provider identity."""
    if (
        record.plan_code != "custom"
        or record.provider != BillingRecord.Provider.DIRECT
        or not record.external_id.startswith(PAYMENT_INTENT_PREFIX)
        or not is_billing_provider_reference(record.external_id)
    ):
        return None
    quote = (
        CustomCheckoutQuote.objects.select_related("policy", "intent", "project")
        .filter(
            intent__charge_id=record.pk,
            project_id=record.subscription.project_id,
            workspace_id=record.subscription.project.account_id,
        )
        .first()
    )
    if quote is None or not isinstance(quote.selection, dict):
        return None
    try:
        snapshot_matches = record.reserved_plan == snapshot_plan(
            plan_snapshot(quote)
        ) and quote.terms_digest == digest(terms_for(quote))
    except KeyError, TypeError, ValueError, ArithmeticError:
        return None
    if (
        not snapshot_matches
        or not quote.owner_identity
        or (quote.owner_id is not None and quote.owner_identity != str(quote.owner_id))
        or quote.intent.owner_id != quote.owner_id
        or quote.intent.subscription_id != record.subscription_id
        or quote.intent.integration_identity != checkout_integration_identity()
        or quote.intent.integration_identity != quote.policy.integration_identity
        or (record.amount_minor, record.currency) != (quote.amount_minor, quote.currency)
        or not quote.issued_at <= quote.intent.created_at < quote.expires_at
    ):
        return None
    return quote


def custom_intent_link_eligible(intent):
    """Hide links after exact expiry, approval loss or runtime readiness loss."""
    quote = anchor(intent.charge)
    now = timezone.now()
    return bool(
        quote
        and quote.expires_at > now
        and quote.policy.revoked_at is None
        and current_policy(now) == quote.policy
        and payable(quote.project, quote.policy, quote.selection, now)
    )


def settle_custom_payment(record, payment):
    """Caller holds the verified charge lock; grant once in the same DB transaction."""
    quote = anchor(record)
    if quote is None:
        return "conflict"
    if (
        not isinstance(payment, dict)
        or payment.get("status") != "success"
        or payment.get("reference") != record.external_id
        or type(payment.get("amount")) is not int
        or payment["amount"] != record.amount_minor
        or payment.get("currency") != record.currency
        or not isinstance(payment.get("paid_at"), str)
        or len(payment["paid_at"]) > 40
    ):
        return "conflict"
    try:
        paid_at = datetime.fromisoformat(payment["paid_at"])
    except KeyError, TypeError, ValueError:
        return "conflict"
    now = timezone.now()
    if (
        paid_at.utcoffset() is None
        or not quote.intent.created_at <= paid_at < quote.expires_at
        or paid_at > now
        or quote.policy.revoked_at is not None
    ):
        return "conflict"
    lock_workspace(quote.workspace_id)
    now = timezone.now()
    record.refresh_from_db()
    quote = anchor(record)
    if quote is None:
        return "conflict"
    policy = CustomCheckoutPolicy.objects.select_for_update().get(pk=quote.policy_id)
    if (
        record.status == BillingRecord.Status.REFUNDED
        or policy.revoked_at is not None
        or paid_at > now
    ):
        return "conflict"
    if record.status == BillingRecord.Status.SUCCEEDED:
        return "already"
    project = quote.project
    if (
        not project.is_active
        or not project.account.is_active
        or project.environment != "production"
        or quote.owner_id is None
        or BillingRefund.objects.filter(
            billing_record=record,
            status=BillingRefund.Status.PROCESSED,
        ).exists()
        or not AccountMembership.objects.filter(
            account_id=quote.workspace_id,
            user_id=quote.owner_id,
            is_active=True,
            user__is_active=True,
            role=AccountMembership.Role.OWNER,
        ).exists()
        or not eligible_workspace(project, now)
        or not checkout_runtime_ready(project, policy, quote.selection)
    ):
        return "conflict"
    subscription = ProjectSubscription.objects.select_for_update().get(pk=record.subscription_id)
    # A prior expired self-service period can be superseded only after the
    # independently verified runtime gate has reconciled its exact old escrow.
    WorkspaceEnterpriseContract.objects.filter(
        workspace_id=quote.workspace_id,
        status=WorkspaceEnterpriseContract.Status.APPROVED,
        valid_until__lte=now,
    ).update(status=WorkspaceEnterpriseContract.Status.SUPERSEDED, status_changed_at=now)
    ends = now + PERIOD
    contract = WorkspaceEnterpriseContract.objects.create(
        workspace_id=quote.workspace_id,
        reference=f"self-service-custom:{quote.pk}",
        valid_from=now,
        valid_until=ends,
        approved_at=now,
    )
    selection = quote.selection
    period = CustomWorkspacePeriod.objects.create(
        workspace_id=quote.workspace_id,
        quote=quote,
        record=record,
        contract=contract,
        starts_at=now,
        ends_at=ends,
        credit_units=selection["capacity_units"],
        project_limit=selection["workspace_projects"],
        retention_days=selection["retention_days"],
        delivery_capacity_per_second=selection["delivery_capacity_per_second"],
        payload_policy=selection["credit_unit_policy_id"],
        provider_paid_at=paid_at,
        verified_at=now,
    )
    clear_renewal(subscription)
    subscription.plan_code = "custom"
    subscription.provider = ProjectSubscription.Provider.DIRECT
    subscription.status = ProjectSubscription.Status.ACTIVE
    subscription.current_period_end = ends
    subscription.metadata = {**subscription.metadata, "custom_period_id": str(period.pk)}
    subscription.save(
        update_fields=[
            "plan_code",
            "provider",
            "status",
            "current_period_end",
            "metadata",
            "updated_at",
        ]
    )
    # Do not inflate a legacy project quota; the exact paid-period runtime
    # authority, not a Free/Team calendar fallback, consumes Custom units.
    record.status = BillingRecord.Status.SUCCEEDED
    record.save(update_fields=["status"])
    return "succeeded"


def revoke_custom_period(record):
    """Stop exact period authority, without revoking an unrelated purchase."""
    now = timezone.now()
    period = CustomWorkspacePeriod.objects.select_for_update().filter(record=record).first()
    if period and period.revoked_at is None:
        period.revoked_at = now
        period.save(update_fields=["revoked_at"])
        WorkspaceEnterpriseContract.objects.filter(
            pk=period.contract_id,
            workspace_id=period.workspace_id,
            status=WorkspaceEnterpriseContract.Status.APPROVED,
        ).update(status=WorkspaceEnterpriseContract.Status.REVOKED, status_changed_at=now)


def reconcile_custom_refund(record, refund, *, full):
    """Keep historical receipts; stop new authority, never guess spent credits."""
    revoke_custom_period(record)
    if full:
        record.status = BillingRecord.Status.REFUNDED
        record.save(update_fields=["status"])
    # Runtime seal/used credits must be reconciled independently. Never erase
    # funded deliveries, retained history, or another purchase.
    refund.requires_review = True
    refund.reconciled = True
    refund.save(update_fields=["requires_review", "reconciled", "updated_at"])
    return "processed"
