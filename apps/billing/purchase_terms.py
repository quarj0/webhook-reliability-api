"""Keep accepted commercial terms independent of later catalog edits."""

import re

from django.conf import settings

PAYMENT_INTENT_PREFIX = "whr-intent-"
EVENT_PLAN_INTENT_PREFIX = "whr-plan-v2-"
_EVENT_PLAN_INTENT_REFERENCE = re.compile(EVENT_PLAN_INTENT_PREFIX + r"[0-9a-f]{32}")
_PAYMENT_INTENT_REFERENCE = re.compile(PAYMENT_INTENT_PREFIX + r"[0-9a-f]{32}")
FLEX_MAX_BUNDLES_PER_CHECKOUT = 20
# Use a common safe integer bound for gateway amounts and the grant ledger.
_MAX_FLEX_TOTAL = 2_147_483_647


def is_event_plan_reference(value):
    return isinstance(value, str) and _EVENT_PLAN_INTENT_REFERENCE.fullmatch(value) is not None


def is_billing_provider_reference(value):
    # Keep established references and use Paystack's documented allowed
    # characters for new intents. Settlement still requires a recorded charge.
    return isinstance(value, str) and (
        value.startswith("whr_") or _PAYMENT_INTENT_REFERENCE.fullmatch(value) is not None
        or is_event_plan_reference(value)
    )


def flex_bundle_limit(plan):
    if not plan or plan["billing_kind"] != "credits" or plan["monthly_event_quota"] is not None:
        return 0
    return min(
        FLEX_MAX_BUNDLES_PER_CHECKOUT,
        _MAX_FLEX_TOTAL // plan["amount_minor"],
        _MAX_FLEX_TOTAL // plan["credits_per_purchase"],
    )


def flex_purchase_terms(plan, bundles):
    """Quote one charge and one aggregate grant from server-priced bundles."""
    if not 1 <= bundles <= flex_bundle_limit(plan):
        return None
    return {
        **plan,
        "amount_minor": plan["amount_minor"] * bundles,
        "credits_per_purchase": plan["credits_per_purchase"] * bundles,
    }


def snapshot_plan(plan):
    return {
        key: plan[key]
        for key in (
            "amount_minor", "currency", "billing_kind",
            "monthly_event_quota", "credits_per_purchase",
        )
    }


def record_plan(record, catalog):
    """Resolve immutable terms across the production and development histories."""
    legacy_terms = getattr(record, "purchase_terms", None)
    if legacy_terms is not None:
        legacy = get_snapshot_terms(record)
        if legacy is None or record.plan_code not in ("team", "flex") or (
            record.plan_code == "team" and legacy["billing_kind"] != "period"
        ) or (record.plan_code == "flex" and legacy["billing_kind"] != "credits"):
            return None
        original_plan = snapshot_plan(legacy)
        if record.reserved_plan is not None and record.reserved_plan != original_plan:
            return None
        return original_plan
    if record.reserved_plan is None:
        if settings.HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG:
            # Reconcile unsnapshotted purchases with the original catalog before cutover.
            return None
        return catalog().get(record.plan_code)
    plan = record.reserved_plan
    if not isinstance(plan, dict) or set(plan) != {
        "amount_minor", "currency", "billing_kind",
        "monthly_event_quota", "credits_per_purchase",
    }:
        return None
    quota = plan["monthly_event_quota"]
    credits = plan["credits_per_purchase"]
    if (
        type(plan["amount_minor"]) is not int
        or plan["amount_minor"] != record.amount_minor
        or plan["currency"] != record.currency
        or plan["billing_kind"] not in ("period", "credits")
        or (quota is not None and (type(quota) is not int or quota < 1))
        or (plan["billing_kind"] == "credits" and (type(credits) is not int or credits < 1))
        or (record.plan_code == "team" and plan["billing_kind"] != "period")
        or (record.plan_code == "flex" and plan["billing_kind"] != "credits")
    ):
        return None
    return plan


TEAM_PERIOD_DAYS = 30


def snapshot_purchase_terms(plan):
    credits = plan["billing_kind"] == "credits"
    return {
        "version": 1,
        "billing_kind": plan["billing_kind"],
        "amount_minor": plan["amount_minor"],
        "currency": plan["currency"],
        "monthly_event_quota": plan["monthly_event_quota"],
        "credits_per_purchase": plan["credits_per_purchase"] if credits else 0,
        "period_days": 0 if credits else TEAM_PERIOD_DAYS,
    }


def get_snapshot_terms(record):
    """Validate persisted version and its binding to the recorded charge."""
    terms = record.purchase_terms
    if (
        not isinstance(terms, dict)
        or type(terms.get("version")) is not int
        or terms["version"] != 1
    ):
        return None
    amount = terms.get("amount_minor")
    currency = terms.get("currency")
    quota = terms.get("monthly_event_quota")
    credits = terms.get("credits_per_purchase")
    period = terms.get("period_days")
    if (
        type(amount) is not int
        or amount != record.amount_minor
        or currency != record.currency
        or "monthly_event_quota" not in terms
        or (quota is not None and (type(quota) is not int or quota < 1))
        or type(credits) is not int
        or type(period) is not int
    ):
        return None
    if (
        terms.get("billing_kind") == "period"
        and period == TEAM_PERIOD_DAYS
        and credits == 0
    ):
        return terms
    if terms.get("billing_kind") == "credits" and credits > 0 and period == 0:
        return terms
    return None
