"""Keep accepted commercial terms independent of later catalog edits."""

from django.conf import settings

FLEX_MAX_BUNDLES_PER_CHECKOUT = 20
# Use a common safe integer bound for gateway amounts and the grant ledger.
_MAX_FLEX_TOTAL = 2_147_483_647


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
    """Historical unsnapshotted references still require the cutover gate."""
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
