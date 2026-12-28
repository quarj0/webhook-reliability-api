"""Verify Paystack refund state before changing project billing entitlements.

Webhooks only enqueue references; trusted API responses determine whether a refund
actually completed. Ambiguous or partially used purchases require manual review.
"""

import logging
from urllib.parse import quote

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.billing.go_escrow_balances import escrow_requires_refund_review, request_refund_seal
from apps.billing.renewal import (
    checkout_integration_identity,
    clear_renewal,
    payment_intent_integration_matches,
)
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import (
    BillingRecord,
    BillingRefund,
    ProjectSubscription,
)
from apps.webhooks.models import Event, Project, UsageMonthly

logger = logging.getLogger(__name__)
REFUND_EVENTS = {
    "refund.pending", "refund.processing", "refund.needs-attention",
    "refund.failed", "refund.processed",
}


def _as_minor(value):
    if isinstance(value, bool):
        return None
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        parsed = int(value) if len(value) < 18 else 0
        return parsed if parsed > 0 else None
    return None


def reconcile_paystack_refund(*, reference, refund_reference, amount_minor, currency):
    """Fetch provider-confirmed refund state; record once, adjust only unused full grants."""
    from apps.alerts.credits import PLAN_CODE, freeze_refunded_pack
    from apps.billing.commercial_offers import commercial_charge_anchor, is_commercial_reference
    from apps.billing.custom_checkout import (
        anchor as custom_charge_anchor,
    )
    from apps.billing.custom_checkout import reconcile_custom_refund, revoke_custom_period
    from apps.billing.event_plan_authority import (
        event_plan_anchor,
        reconcile_event_plan_refund,
        revoke_event_plan_purchase,
    )
    from apps.billing.payment_sandbox_evidence import payment_domain_matches
    from apps.billing.purchase_terms import EVENT_PLAN_INTENT_PREFIX, record_plan
    from apps.billing.views import _paystack, _plan_catalog

    def versioned_anchor_matches(record, verified=None):
        if record.plan_code == "custom":
            anchor = custom_charge_anchor(record)
        elif reference.startswith(EVENT_PLAN_INTENT_PREFIX):
            anchor = event_plan_anchor(record)
        else:
            return True
        return anchor is not None and (
            verified is None or payment_domain_matches(anchor.policy, verified)
        )

    charge = BillingRecord.objects.filter(
        provider=BillingRecord.Provider.DIRECT, external_id=reference
    ).select_related("subscription").first()
    if charge is None:
        # Another application's Paystack payment must not touch Hookstride data.
        return "unknown"
    if is_commercial_reference(reference) and commercial_charge_anchor(charge) is None:
        # A provider/account change requires explicit reconciliation, rather
        # than attributing a new-catalog refund to a different integration.
        return "mismatch"
    if not versioned_anchor_matches(charge):
        return "mismatch"
    identity = checkout_integration_identity()
    if not payment_intent_integration_matches(reference, charge.pk, identity):
        return "mismatch"
    amount_minor = _as_minor(amount_minor)
    if amount_minor is None or not isinstance(currency, str):
        return "invalid"
    if currency.upper() != charge.currency or amount_minor > charge.amount_minor:
        return "mismatch"

    # Both lookups are scoped to the active Paystack API key/environment.
    verified_charge = _paystack(f"/transaction/verify/{quote(reference, safe='')}")
    if not isinstance(verified_charge, dict) or not (
        verified_charge.get("reference") == reference
        and verified_charge.get("currency") == charge.currency
        and verified_charge.get("amount") == charge.amount_minor
        and type(verified_charge.get("id")) is int
    ):
        return "mismatch"
    if not versioned_anchor_matches(charge, verified_charge):
        return "mismatch"
    transaction_id = verified_charge["id"]
    provider_refunds = _paystack(f"/refund?transaction={transaction_id}")
    if not isinstance(provider_refunds, list):
        return "mismatch"
    matches = [
        refund for refund in provider_refunds
        if isinstance(refund, dict)
        and type(refund.get("id")) is int
        and refund.get("transaction") == transaction_id
        and _as_minor(refund.get("amount")) == amount_minor
        and refund.get("currency") == charge.currency
        and (
            not refund_reference
            or refund.get("reference") == refund_reference
        )
    ]
    if not matches:
        # The webhook may arrive before Paystack's refunds list is consistent.
        # Retry rather than permanently acknowledging an unrecorded refund.
        raise ValueError("Paystack has not returned the matching refund yet.")
    if len(matches) != 1:
        # A failed attempt followed by a successful attempt can share the
        # same amount and a null webhook reference. Persist each verified
        # provider refund, require owner review, and never guess which grant
        # should be revoked. Provider IDs provide stable idempotency.
        if any(item.get("status") not in BillingRefund.Status.values for item in matches):
            return "mismatch"
        with transaction.atomic():
            record = BillingRecord.objects.select_for_update().get(pk=charge.pk)
            if not payment_intent_integration_matches(reference, record.pk, identity):
                return "mismatch"
            if is_commercial_reference(reference) and commercial_charge_anchor(record) is None:
                return "mismatch"
            if not versioned_anchor_matches(record, verified_charge):
                return "mismatch"
            workspace_id = record.subscription.project.account_id
            lock_workspace(workspace_id)
            processed = False
            for item in matches:
                refund, _ = BillingRefund.objects.select_for_update().get_or_create(
                    provider_refund_id=str(item["id"]),
                    defaults={
                        "billing_record": record,
                        "refund_reference": str(item.get("reference") or "")[:100],
                        "amount_minor": amount_minor,
                        "currency": charge.currency,
                        "status": item["status"],
                    },
                )
                if refund.billing_record_id != record.pk or (
                    refund.amount_minor != amount_minor or refund.currency != charge.currency
                ):
                    logger.error("Refund id collided with another billing charge.")
                    return "mismatch"
                if refund.status != BillingRefund.Status.PROCESSED:
                    refund.status = item["status"]
                processed |= refund.status == BillingRefund.Status.PROCESSED
                refund.requires_review = True
                refund.reconciled = refund.reconciled or (
                    item["status"] == BillingRefund.Status.PROCESSED
                )
                refund.save(
                    update_fields=["status", "requires_review", "reconciled", "updated_at"]
                )
            if processed and reference.startswith(EVENT_PLAN_INTENT_PREFIX):
                revoke_event_plan_purchase(record)
            elif processed and record.plan_code == PLAN_CODE:
                freeze_refunded_pack(record)
            elif processed and record.plan_code == "custom":
                revoke_custom_period(record)
            elif processed and record.status == BillingRecord.Status.SUCCEEDED:
                request_refund_seal(workspace_id, record.occurred_at, timezone.now())
            if record.status in (
                BillingRecord.Status.SUCCEEDED,
                BillingRecord.Status.UNVERIFIED,
                BillingRecord.Status.PENDING,
                BillingRecord.Status.FAILED,
                BillingRecord.Status.ABANDONED,
            ) and any(
                item["status"] == BillingRefund.Status.PROCESSED
                and amount_minor == record.amount_minor
                for item in matches
            ):
                # A pending checkout can settle concurrently with this refund.
                # Mark it refunded under the record lock so later success
                # reconciliation cannot grant credits that were returned.
                record.status = BillingRecord.Status.REFUNDED
                record.save(update_fields=["status"])
        logger.warning("Multiple Paystack refunds matched; manual billing review required.")
        return "ambiguous"
    confirmed = matches[0]
    status = confirmed.get("status")
    if status not in BillingRefund.Status.values:
        return "mismatch"
    refund_id = str(confirmed["id"])

    with transaction.atomic():
        # Match payment settlement: charge, workspace, then subscription.
        record = BillingRecord.objects.select_for_update().get(pk=charge.pk)
        if not payment_intent_integration_matches(reference, record.pk, identity):
            return "mismatch"
        if is_commercial_reference(reference) and commercial_charge_anchor(record) is None:
            return "mismatch"
        if not versioned_anchor_matches(record, verified_charge):
            return "mismatch"
        workspace_id = record.subscription.project.account_id
        lock_workspace(workspace_id)
        subscription = ProjectSubscription.objects.select_for_update().get(
            pk=charge.subscription_id
        )
        if record.status not in (
            BillingRecord.Status.SUCCEEDED,
            BillingRecord.Status.REFUNDED,
            BillingRecord.Status.UNVERIFIED,
            BillingRecord.Status.PENDING,
            BillingRecord.Status.FAILED,
            BillingRecord.Status.ABANDONED,
        ):
            return "mismatch"
        refund, _ = BillingRefund.objects.select_for_update().get_or_create(
            provider_refund_id=refund_id,
            defaults={
                "billing_record": record,
                "refund_reference": str(confirmed.get("reference") or "")[:100],
                "amount_minor": amount_minor,
                "currency": charge.currency,
                "status": status,
            },
        )
        if refund.billing_record_id != record.pk or (
            refund.amount_minor != amount_minor or refund.currency != charge.currency
        ):
            logger.error("Refund id collided with another billing charge.")
            return "mismatch"
        if refund.status == BillingRefund.Status.PROCESSED and status != "processed":
            # Out-of-order webhooks may arrive after a refund has settled.
            return "already"
        if refund.status != status:
            refund.status = status
            refund.save(update_fields=["status", "updated_at"])

        if status != BillingRefund.Status.PROCESSED:
            return status
        if refund.reconciled:
            return "already"

        if reference.startswith(EVENT_PLAN_INTENT_PREFIX):
            full = amount_minor == record.amount_minor and not BillingRefund.objects.filter(
                billing_record=record, status=BillingRefund.Status.PROCESSED,
            ).exclude(pk=refund.pk).exists()
            return reconcile_event_plan_refund(record, refund, full=full)
        if record.plan_code == "custom":
            full = amount_minor == record.amount_minor and not BillingRefund.objects.filter(
                billing_record=record, status=BillingRefund.Status.PROCESSED,
            ).exclude(pk=refund.pk).exists()
            return reconcile_custom_refund(record, refund, full=full)
        if record.plan_code == PLAN_CODE:
            adjusted, spent = freeze_refunded_pack(record)
            full = amount_minor == record.amount_minor and not BillingRefund.objects.filter(
                billing_record=record, status=BillingRefund.Status.PROCESSED,
            ).exclude(pk=refund.pk).exists()
            if full:
                record.status = BillingRecord.Status.REFUNDED
                record.save(update_fields=["status"])
            refund.entitlement_adjusted = adjusted
            refund.requires_review = not full or spent or not adjusted
            refund.reconciled = True
            refund.save(update_fields=[
                "entitlement_adjusted", "requires_review", "reconciled", "updated_at",
            ])
            return "processed"
        if record.status == BillingRecord.Status.SUCCEEDED:
            request_refund_seal(workspace_id, record.occurred_at, timezone.now())
        if record.plan_code == "team":
            clear_renewal(subscription)
            subscription.save(update_fields=["metadata", "updated_at"])

        full_refund = amount_minor == record.amount_minor and not (
            BillingRefund.objects.filter(
                billing_record=record,
                status=BillingRefund.Status.PROCESSED,
            ).exclude(pk=refund.pk).exists()
        )
        if record.status == BillingRecord.Status.SUCCEEDED and full_refund:
            record.status = BillingRecord.Status.REFUNDED
            record.save(update_fields=["status"])

        # No automatic adjustment for partial or multiple refunds: credits
        # cannot be reliably assigned to an individual past purchase.
        if not full_refund:
            refund.requires_review = True
        elif record.status == BillingRecord.Status.REFUNDED:
            # Do not revoke a newer purchase or credits that may have been used.
            later_purchase = BillingRecord.objects.filter(
                subscription=subscription,
                provider=BillingRecord.Provider.DIRECT,
                status=BillingRecord.Status.SUCCEEDED,
                occurred_at__gt=record.occurred_at,
            ).exclude(pk=record.pk).exclude(plan_code=PLAN_CODE).exists()
            activity_after_purchase = Event.objects.filter(
                endpoint__project__account_id=workspace_id,
                created_at__gte=record.occurred_at,
            ).exists()
            # Retained usage proves activity even after individual events are pruned.
            activity_after_purchase |= UsageMonthly.objects.filter(
                project__account_id=workspace_id,
                period_start__gte=record.occurred_at.date().replace(day=1),
                events_ingested__gt=0,
            ).exists()
            if record.purchase_terms is not None or record.reserved_plan is not None:
                terms = record_plan(record, _plan_catalog)
                proven = bool(terms) and (
                    record.plan_code == "team" and terms["billing_kind"] == "period"
                    or record.plan_code == "flex"
                    and terms["billing_kind"] == "credits"
                    and terms["credits_per_purchase"] == record.credits_granted
                )
            elif record.plan_code == "flex":
                # A settled grant proves the quantity, not the current catalog.
                proven = bool(record.credits_granted)
            else:
                offer = _plan_catalog().get(record.plan_code)
                proven = bool(offer) and (
                    record.amount_minor == offer["amount_minor"]
                    and record.currency == offer["currency"]
                )
            if (
                subscription.provider != ProjectSubscription.Provider.DIRECT
                or subscription.plan_code != record.plan_code
                or later_purchase
                or activity_after_purchase
                or escrow_requires_refund_review(workspace_id, record.occurred_at)
                or not proven
            ):
                refund.requires_review = True
            elif record.plan_code == "flex":
                credits = int((subscription.metadata or {}).get("flex_credits", 0))
                grant = record.credits_granted
                if grant is None or grant <= 0 or credits < grant:
                    refund.requires_review = True
                else:
                    metadata = dict(subscription.metadata or {})
                    metadata["flex_credits"] = credits - grant
                    subscription.metadata = metadata
                    if metadata["flex_credits"] == 0:
                        subscription.plan_code = "free"
                        subscription.current_period_end = None
                        Project.objects.filter(pk=subscription.project_id).update(
                            monthly_event_quota=settings.CONTROL_DEFAULT_EVENT_QUOTA
                        )
                    subscription.save(
                        update_fields=["metadata", "plan_code", "current_period_end", "updated_at"]
                    )
                    refund.entitlement_adjusted = True
            elif record.plan_code == "team":
                # Multiple prepaid periods can overlap; never erase an earlier one.
                other_team_purchases = BillingRecord.objects.filter(
                    subscription=subscription,
                    provider=BillingRecord.Provider.DIRECT,
                    plan_code="team",
                    status__in=[
                        BillingRecord.Status.SUCCEEDED, BillingRecord.Status.REFUNDED,
                    ],
                ).exclude(pk=record.pk).exists()
                if other_team_purchases:
                    refund.requires_review = True
                else:
                    subscription.plan_code = "free"
                    subscription.current_period_end = None
                    Project.objects.filter(pk=subscription.project_id).update(
                        monthly_event_quota=settings.CONTROL_DEFAULT_EVENT_QUOTA
                    )
                    subscription.save(
                        update_fields=["plan_code", "current_period_end", "updated_at"]
                    )
                    refund.entitlement_adjusted = True
            else:
                refund.requires_review = True
        # The charge may have been refunded before its success webhook was
        # reconciled. It must never receive a second credit from that webhook.
        elif record.status != BillingRecord.Status.REFUNDED:
            if record.status in (
                BillingRecord.Status.UNVERIFIED, BillingRecord.Status.PENDING,
                BillingRecord.Status.FAILED, BillingRecord.Status.ABANDONED,
            ) and full_refund:
                record.status = BillingRecord.Status.REFUNDED
                record.save(update_fields=["status"])
            else:
                refund.requires_review = True

        refund.reconciled = True
        refund.save(update_fields=[
            "requires_review", "entitlement_adjusted", "reconciled", "updated_at",
        ])
        if refund.requires_review:
            logger.warning("Paystack refund requires billing review: record=%s", record.pk)
        return "processed"
