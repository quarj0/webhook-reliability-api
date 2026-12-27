"""Versioned Flex/Team commercial authority; never a legacy balance grant."""

import re
from datetime import datetime, timedelta

from django.conf import settings
from django.core import signing
from django.db import connection
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from apps.controlplane.models import BillingRecord, BillingRefund, ProjectSubscription
from apps.webhooks.models import Project

from .capacity_quote_api import _scope
from .custom_checkout import _lock_paid_owner, digest, terms_for
from .custom_eligibility import expired_self_service_contract
from .custom_periods import legacy_event_purchase_allowed
from .models import (
    EventPlanCheckoutPolicy,
    EventPlanCheckoutQuote,
    EventPlanPurchase,
    WorkspaceEnterpriseContract,
)
from .pricing_preview_api import (
    PRICING_SALT,
    PRICING_SCHEMA_VERSION,
    PricingSelection,
    _pricing_response,
    pricing_catalog_revision,
)
from .purchase_terms import is_event_plan_reference, snapshot_plan
from .renewal import checkout_integration_identity
from .usd_fx import FX_NAME
from .workspace_entitlements import active_paid_subscriptions, lock_workspace

PLAN_CODES = ("flex", "team")
HASH = re.compile(r"[a-f0-9]{64}")
WINDOW = timedelta(minutes=10)
ACTIVATION_REVIEW_WINDOW = timedelta(minutes=15)


def current_event_plan_policy(plan, now, *, lock=False):
    rows = EventPlanCheckoutPolicy.objects.filter(
        plan_code=plan, approved_at__lte=now, effective_from__lte=now,
    ).order_by("-effective_from")
    policy = (rows.select_for_update() if lock else rows).first()
    if (
        policy is None or policy.revoked_at is not None or policy.effective_until <= now
        or policy.catalog_revision != pricing_catalog_revision()
        or policy.integration_identity != checkout_integration_identity()
        or not HASH.fullmatch(policy.integration_identity)
        or not HASH.fullmatch(policy.runtime_manifest_digest)
        or policy.settlement_currency != "GHS" or policy.fx_source != FX_NAME
        or policy.tax_mode != "included_as_quoted"
        or not policy.approval_reference.strip() or not policy.terms_version.strip()
    ):
        return None
    return policy


def decode_event_plan_preview(token, project, actor, now):
    try:
        signed = signing.loads(token, salt=PRICING_SALT)
    except (signing.BadSignature, TypeError, ValueError):
        raise NotFound() from None
    if not isinstance(signed, dict) or signed.get("scope") != _scope(project, actor):
        raise NotFound()
    if (
        signed.get("version") != PRICING_SCHEMA_VERSION
        or signed.get("revision") != pricing_catalog_revision()
        or type(signed.get("expires")) is not int
        or signed["expires"] <= now.timestamp()
    ):
        raise ValidationError("Pricing preview changed or expired. Refresh pricing.")
    selection = PricingSelection(data=signed.get("selection"))
    selection.is_valid(raise_exception=True)
    if selection.validated_data["plan"] not in PLAN_CODES:
        raise ValidationError("Choose Flex or Team for this checkout.")
    try:
        result = _pricing_response(selection.validated_data)
        result.pop("payment_available", None)
        result.pop("commercial_review_required", None)
    except ValueError:
        raise ValidationError("This configuration requires a commercial quote.") from None
    return result, datetime.fromtimestamp(signed["expires"], tz=now.tzinfo)


def event_plan_checkout_runtime_ready(project, policy, selection):
    """Exact version-aware authority; absent runtime remains unavailable."""
    try:
        from .event_plan_runtime import checkout_runtime_ready
    except ImportError:
        return False
    return checkout_runtime_ready(project, policy, selection) is True


def event_plan_legacy_purchase_allowed(workspace_id):
    if not EventPlanPurchase.objects.filter(workspace_id=workspace_id).exists():
        return True
    if EventPlanPurchase.objects.filter(
        workspace_id=workspace_id, activated_at__isnull=True, revoked_at__isnull=True,
    ).exists():
        return False
    try:
        from .event_plan_runtime import legacy_purchase_allowed
    except ImportError:
        return False
    return legacy_purchase_allowed(workspace_id) is True


def event_plan_eligible(project, plan, now, *, pending_purchase_id=None):
    """Commercial guard; independent runtime must also prove mixed-lot compatibility."""
    workspace_id = project.account_id
    subscription = getattr(project, "subscription", None)
    providers = (ProjectSubscription.Provider.DIRECT, ProjectSubscription.Provider.MANUAL)
    if (
        plan not in PLAN_CODES or not project.is_active or not project.account.is_active
        or project.environment != Project.Environment.PRODUCTION
        or subscription is None or subscription.provider not in providers
        or not legacy_event_purchase_allowed(workspace_id)
    ):
        return False
    pending = EventPlanPurchase.objects.filter(
        workspace_id=workspace_id, activated_at__isnull=True, revoked_at__isnull=True,
    )
    if pending_purchase_id is not None:
        exact = verified_event_plan_purchase(workspace_id, pending_purchase_id)
        if (
            exact is None or exact.activated_at is not None or exact.plan_code != plan
            or exact.quote.project_id != project.pk or exact.activation_review_at is not None
            or exact.activation_deadline <= now or exact.seal_requested_at is not None
        ):
            return False
        pending = pending.exclude(pk=exact.pk)
    if pending.exists():
        return False
    subscriptions = ProjectSubscription.objects.filter(
        project__account_id=workspace_id, project__environment=Project.Environment.PRODUCTION,
    )
    if (
        subscriptions.exclude(provider__in=providers).exclude(
            status=ProjectSubscription.Status.INACTIVE,
        ).exists()
        or subscriptions.exclude(plan_code__in=["free", "flex", "team", "custom"]).exclude(
            status=ProjectSubscription.Status.INACTIVE,
        ).exists()
        or (
            WorkspaceEnterpriseContract.objects.filter(
                workspace_id=workspace_id, status=WorkspaceEnterpriseContract.Status.APPROVED,
            ).exists()
            and expired_self_service_contract(workspace_id, now) is None
        )
    ):
        return False
    # Never replace a funded Team period, even if auto-renewal was cancelled.
    # Flex lots remain independent; runtime must prove each policy separately.
    return not (plan == "team" and (
        active_paid_subscriptions(workspace_id, now=now).filter(plan_code="team").exists()
        or subscriptions.filter(plan_code="team", current_period_end__gt=now).exists()
        or EventPlanPurchase.objects.filter(
            workspace_id=workspace_id, plan_code="team", revoked_at__isnull=True,
            period_ends_at__gt=now,
        ).exists()
    ))


def event_plan_payable(project, policy, selection, now):
    return bool(
        connection.vendor == "postgresql"
        and not settings.HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED
        and policy is not None and policy.plan_code == selection.get("plan")
        and event_plan_eligible(project, policy.plan_code, now)
        and event_plan_checkout_runtime_ready(project, policy, selection)
    )


def plan_price_snapshot(quote):
    flex = quote.selection["plan"] == "flex"
    units = quote.selection["capacity_units"]
    return {
        "amount_minor": quote.amount_minor, "currency": quote.currency,
        "billing_kind": "credits" if flex else "period",
        "monthly_event_quota": None if flex else units,
        "credits_per_purchase": units if flex else None,
    }


def versioned_purchase_terms(quote):
    """Version 2 cannot pass legacy record_plan() or old grant authority."""
    return {
        "version": 2, "plan": quote.selection["plan"],
        "payload_policy": quote.selection["credit_unit_policy_id"],
        "capacity_units": quote.selection["capacity_units"],
        "project_limit": quote.selection["workspace_projects"],
        "retention_days": quote.selection["retention_days"],
        "amount_minor": quote.amount_minor, "currency": quote.currency,
        "quote_id": str(quote.pk), "terms_digest": quote.terms_digest,
        "period_days": 30 if quote.selection["plan"] == "team" else 0,
        "auto_renew": False,
    }


def _quote_matches_record(quote, record, *, require_current_integration):
    if quote is None or quote.intent_id is None or not isinstance(quote.selection, dict):
        return False
    try:
        matched = (
            record.reserved_plan == snapshot_plan(plan_price_snapshot(quote))
            and record.purchase_terms == versioned_purchase_terms(quote)
            and quote.terms_digest == digest(terms_for(quote))
        )
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return False
    return bool(
        matched and record.provider == BillingRecord.Provider.DIRECT
        and is_event_plan_reference(record.external_id)
        and quote.policy.plan_code == record.plan_code == quote.selection.get("plan")
        and quote.selection.get("catalog_revision") == quote.policy.catalog_revision
        and quote.owner_identity
        and (quote.owner_id is None or quote.owner_identity == str(quote.owner_id))
        and quote.intent.owner_id == quote.owner_id
        and quote.intent.subscription_id == record.subscription_id
        and quote.intent.charge_id == record.pk
        and quote.intent.integration_identity == quote.policy.integration_identity
        and (
            not require_current_integration
            or quote.intent.integration_identity == checkout_integration_identity()
        )
        and (record.amount_minor, record.currency) == (quote.amount_minor, quote.currency)
        and quote.issued_at <= quote.intent.created_at < quote.expires_at
    )


def event_plan_anchor(record):
    if not is_event_plan_reference(record.external_id):
        return None
    quote = EventPlanCheckoutQuote.objects.select_related(
        "policy", "intent", "project",
    ).filter(
        intent__charge_id=record.pk, project_id=record.subscription.project_id,
        workspace_id=record.subscription.project.account_id,
    ).first()
    return quote if _quote_matches_record(quote, record, require_current_integration=True) else None


def event_plan_link_eligible(intent):
    quote = event_plan_anchor(intent.charge)
    now = timezone.now()
    return bool(
        quote and quote.expires_at > now and quote.policy.revoked_at is None
        and current_event_plan_policy(quote.policy.plan_code, now) == quote.policy
        and event_plan_payable(quote.project, quote.policy, quote.selection, now)
    )


def verified_event_plan_purchase(workspace_id, purchase_id, *, include_revoked=False):
    rows = EventPlanPurchase.objects.filter(
        pk=purchase_id, workspace_id=workspace_id, workspace__is_active=True,
        record__provider_status="success",
        record__subscription__project__account_id=workspace_id,
        record__subscription__project__environment=Project.Environment.PRODUCTION,
        quote__workspace_id=workspace_id,
    ).select_related("record", "quote", "quote__policy", "quote__intent")
    if include_revoked:
        rows = rows.filter(record__status__in=[
            BillingRecord.Status.SUCCEEDED, BillingRecord.Status.REFUNDED,
        ])
    else:
        rows = rows.filter(revoked_at__isnull=True, record__status=BillingRecord.Status.SUCCEEDED)
    purchase = rows.first()
    if purchase is None:
        return None
    quote, record = purchase.quote, purchase.record
    if (
        quote.project_id != record.subscription.project_id
        or not _quote_matches_record(quote, record, require_current_integration=False)
        or purchase.plan_code != quote.selection.get("plan")
        or purchase.credit_units != quote.selection.get("capacity_units")
        or purchase.project_limit != quote.selection.get("workspace_projects")
        or purchase.retention_days != quote.selection.get("retention_days")
        or purchase.payload_policy != quote.selection.get("credit_unit_policy_id")
        or not quote.intent.created_at <= purchase.provider_paid_at < quote.expires_at
        or purchase.provider_paid_at > purchase.verified_at
        or purchase.activation_deadline != purchase.verified_at + ACTIVATION_REVIEW_WINDOW
    ):
        return None
    if purchase.activated_at is None:
        if (
            purchase.period_starts_at is not None or purchase.period_ends_at is not None
            or purchase.activation_digest
        ):
            return None
    elif (
        not purchase.verified_at <= purchase.activated_at <= purchase.activation_deadline
        or not HASH.fullmatch(purchase.activation_digest)
        or (
            purchase.plan_code == "team"
            and (
                purchase.period_starts_at != purchase.activated_at
                or purchase.period_ends_at != purchase.activated_at + timedelta(days=30)
            )
        )
        or (
            purchase.plan_code == "flex"
            and (purchase.period_starts_at is not None or purchase.period_ends_at is not None)
        )
    ):
        return None
    return purchase


def event_plan_purchase_state(purchase, *, now=None):
    now = now or timezone.now()
    if purchase.revoked_at is not None:
        return "review_required"
    if purchase.activated_at is not None and purchase.activation_review_at is None:
        try:
            from .event_plan_runtime import paid_purchase_activation_confirmed
        except ImportError:
            pass
        else:
            if paid_purchase_activation_confirmed(purchase) is True:
                return "succeeded"
    if purchase.activation_review_at is not None or purchase.activation_deadline <= now:
        return "activation_review_required"
    return "paid_pending_activation"


def event_plan_paid_receipt(record):
    row = EventPlanPurchase.objects.filter(record=record).values_list("pk", flat=True).first()
    if row is None:
        return "review_required", None
    purchase = verified_event_plan_purchase(record.subscription.project.account_id, row)
    if purchase is None:
        return "review_required", None
    return event_plan_purchase_state(purchase), str(purchase.pk)


def event_plan_erasure_blocked(accounts):
    """Paid funding must survive erasure until exact runtime/financial reconciliation."""
    scopes = list(EventPlanPurchase.objects.filter(
        workspace_id__in=accounts,
    ).values_list("workspace_id", flat=True).distinct())
    if not scopes:
        return False
    try:
        from .event_plan_runtime import erasure_allowed
    except ImportError:
        return True
    return any(erasure_allowed(workspace_id) is not True for workspace_id in scopes)


def settle_event_plan_payment(record, payment):
    """Caller owns the exact locked verified charge. Record funding, not activation."""
    quote = event_plan_anchor(record)
    if quote is None or not isinstance(payment, dict):
        return "conflict"
    if (
        payment.get("status") != "success" or payment.get("reference") != record.external_id
        or type(payment.get("amount")) is not int or payment["amount"] != record.amount_minor
        or payment.get("currency") != record.currency
        or not isinstance(payment.get("paid_at"), str) or len(payment["paid_at"]) > 40
    ):
        return "conflict"
    try:
        paid_at = datetime.fromisoformat(payment["paid_at"])
    except (ValueError, TypeError):
        return "conflict"
    now = timezone.now()
    if (
        paid_at.utcoffset() is None or not quote.intent.created_at <= paid_at < quote.expires_at
        or paid_at > now or quote.policy.revoked_at is not None
    ):
        return "conflict"
    lock_workspace(quote.workspace_id)
    now = timezone.now()
    record.refresh_from_db()
    quote = event_plan_anchor(record)
    if quote is None:
        return "conflict"
    policy = EventPlanCheckoutPolicy.objects.select_for_update().get(pk=quote.policy_id)
    if record.status == BillingRecord.Status.REFUNDED or policy.revoked_at is not None:
        return "conflict"
    if record.status == BillingRecord.Status.SUCCEEDED:
        return "already"
    if (
        paid_at > now or not _lock_paid_owner(quote)
        or BillingRefund.objects.filter(
            billing_record=record, status=BillingRefund.Status.PROCESSED,
        ).exists()
        or not event_plan_eligible(quote.project, policy.plan_code, now)
    ):
        return "conflict"
    selection = quote.selection
    EventPlanPurchase.objects.create(
        workspace_id=quote.workspace_id, quote=quote, record=record,
        plan_code=policy.plan_code, credit_units=selection["capacity_units"],
        project_limit=selection["workspace_projects"], retention_days=selection["retention_days"],
        payload_policy=selection["credit_unit_policy_id"],
        provider_paid_at=paid_at, verified_at=now, activation_deadline=now+ACTIVATION_REVIEW_WINDOW,
    )
    record.status = BillingRecord.Status.SUCCEEDED
    record.save(update_fields=["status"])
    return "succeeded"


def revoke_event_plan_purchase(record):
    """Durable exact stop request; never infer remaining credits."""
    row = EventPlanPurchase.objects.select_for_update().filter(
        record=record, workspace_id=record.subscription.project.account_id,
    ).first()
    if row is not None and row.revoked_at is None:
        now = timezone.now()
        row.revoked_at = now
        if row.seal_requested_at is None:
            row.seal_requested_at = now
        row.save(update_fields=["revoked_at", "seal_requested_at"])


def reconcile_event_plan_refund(record, refund, *, full):
    revoke_event_plan_purchase(record)
    if full:
        record.status = BillingRecord.Status.REFUNDED
        record.save(update_fields=["status"])
    refund.requires_review = True
    refund.reconciled = True
    refund.save(update_fields=["requires_review", "reconciled", "updated_at"])
    return "processed"
