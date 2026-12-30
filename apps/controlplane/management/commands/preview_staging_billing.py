"""Inspect staged billing configuration without changing contracts or contacting Paystack."""

import json
import os

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.billing.views import _plan_catalog
from apps.controlplane.models import BillingRecord
from config.billing_catalog import (
    STAGING_FRONTEND_ORIGIN,
    catalog_defaults,
    is_isolated_staging_catalog_host,
    preserves_staging_legacy_settlement,
)


def _offer(plan):
    return {
        key: plan.get(key)
        for key in ("amount_minor", "currency", "monthly_event_quota", "credits_per_purchase")
    }


def _key_mode(secret):
    key = secret.strip()
    if not key:
        return "disabled"
    if key.startswith("sk_test_") and key != "sk_test_":
        return "test_prefix_only"
    if key.startswith("sk_live_"):
        return "live"
    return "unrecognized"


def _unsettled_legacy_count():
    return BillingRecord.objects.filter(
        provider=BillingRecord.Provider.DIRECT,
        plan_code__in=("team", "flex"),
        reserved_plan__isnull=True,
    ).exclude(
        status__in=(
            BillingRecord.Status.SUCCEEDED,
            BillingRecord.Status.ABANDONED,
            BillingRecord.Status.REFUNDED,
        )
    ).exclude(provider_status__in=("failed", "abandoned")).count()


def _legacy_settled_refund_counts():
    settled = BillingRecord.objects.filter(
        provider=BillingRecord.Provider.DIRECT,
        plan_code__in=("team", "flex"),
        reserved_plan__isnull=True,
        status=BillingRecord.Status.SUCCEEDED,
    )
    supported_flex = settled.filter(plan_code="flex", credits_granted__gt=0)
    return {
        "flex_with_recorded_grant": supported_flex.count(),
        "without_authoritative_refund_terms": settled.exclude(
            plan_code="flex", credits_granted__gt=0,
        ).count(),
    }


def _preview():
    if not is_isolated_staging_catalog_host(settings.ALLOWED_HOSTS):
        raise CommandError(
            "The staging billing preflight requires api-dev.hookstride.com as the API host; "
            "only the canonical staging Worker may also be allowed."
        )

    key_mode = _key_mode(settings.PAYSTACK_SECRET_KEY)
    override = bool(os.getenv("BILLING_PLANS_JSON", "").strip())
    active = _plan_catalog()
    revised_free, revised = catalog_defaults(revised=True)
    pending_legacy = _unsettled_legacy_count()
    historical = _legacy_settled_refund_counts()
    revised_enabled = settings.HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG
    preserves_unsettled = preserves_staging_legacy_settlement(
        allowed_hosts=settings.ALLOWED_HOSTS,
        frontend_origin=settings.HOOKSTRIDE_FRONTEND_ORIGIN,
        paystack_key=settings.PAYSTACK_SECRET_KEY,
        override=override,
    ) and (revised_enabled or active == _plan_catalog(legacy_defaults=True))
    blockers = []
    if settings.HOOKSTRIDE_FRONTEND_ORIGIN != STAGING_FRONTEND_ORIGIN:
        blockers.append("The canonical staging frontend origin is not configured.")
    if not settings.HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED:
        blockers.append("Pause new reservations and renewals before the cutover check.")
    if key_mode != "test_prefix_only":
        blockers.append("Paystack test-mode credential is not configured.")
    if override:
        blockers.append("BILLING_PLANS_JSON overrides the default offers.")
    if pending_legacy and not preserves_unsettled:
        blockers.append("Legacy pending payments without reserved terms require reconciliation.")

    if historical["without_authoritative_refund_terms"]:
        blockers.append("Review historical paid records without authoritative refund terms.")

    return {
        "historical_unsnapshotted_settled": historical,
        "catalog_source": "operator_override" if override else "defaults",
        "revised_sandbox_catalog_flag": revised_enabled,
        "unsnapshotted_settlement_legacy_defaults_preserved": preserves_unsettled,
        "commercial_entitlements_flag": settings.HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED,
        "reservations_paused": settings.HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED,
        "paystack_key_mode": key_mode,
        "unsnapshotted_unsettled_legacy_count": pending_legacy,
        "active": {
            "default_event_quota": settings.CONTROL_DEFAULT_EVENT_QUOTA,
            "catalog_free_quota": settings.HOOKSTRIDE_FREE_PLAN["monthly_event_quota"],
            "offers": {plan: _offer(active[plan]) for plan in ("team", "flex") if plan in active},
        },
        "proposed_preview_not_a_checkout_quote": {
            "default_event_quota": revised_free,
            "offers": {plan: _offer(offer) for plan, offer in revised.items()},
        },
        "local_blockers": blockers,
        "provider_mode_verified": False,
    }


class Command(BaseCommand):
    help = "Read-only staging billing preflight and revised default catalog preview."

    def handle(self, *args, **options):
        return json.dumps(_preview(), indent=2, sort_keys=True)
