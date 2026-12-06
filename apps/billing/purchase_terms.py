"""Versioned terms written before initializing a direct charge."""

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
