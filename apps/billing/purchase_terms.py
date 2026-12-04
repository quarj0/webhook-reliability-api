"""Keep accepted commercial terms independent of later catalog edits."""

from django.conf import settings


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
