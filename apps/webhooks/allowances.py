"""Read-only plan and balance facts shared by the dashboard and Support."""

from django.utils import timezone

from apps.billing.team_periods import period_balances
from apps.billing.workspace_entitlements import flex_credits, workspace_entitlement

from .models import UsageMonthly
from .usage import current_period_start, workspace_monthly_used


def usage_snapshot(project, *, current=None):
    period = current_period_start()
    usage = current or UsageMonthly.objects.filter(project=project, period_start=period).first()
    entitlement = workspace_entitlement(project)
    credits = sum(flex_credits(item) for item in entitlement.flex)
    credits_only = entitlement.plan == "flex" or entitlement.flex_suspended
    limit = entitlement.monthly_limit
    monthly_used = workspace_monthly_used(project.account_id, period)
    balances = period_balances(entitlement, timezone.now())
    remaining = None if credits_only or limit is None else max(0, limit - monthly_used)
    if balances:
        undated = [row.project.monthly_event_quota for row in entitlement.team
                   if row.current_period_end is None]
        if limit is not None:
            remaining = sum(max(0, cap - used) for _, _, _, cap, used in balances)
            if undated:
                remaining += max(0, sum(undated) - monthly_used)
    subscription = getattr(project, "subscription", None)
    return {
        "period_start": period.isoformat(),
        "events_accepted": usage.events_ingested if usage else 0,
        "workspace_monthly_events": monthly_used,
        "allowance_type": "credits" if credits_only else "monthly",
        "event_quota": None if credits_only else limit,
        "events_remaining": remaining,
        "allowance_window": (
            "prepaid_period" if balances else "credits" if credits_only else "calendar_month"
        ),
        "team_periods": [
            {"start": start.isoformat(), "end": end.isoformat(), "limit": cap,
             "used": used, "remaining": None if cap is None else max(0, cap - used)}
            for _, start, end, cap, used in balances
        ],
        "flex_credits_remaining": credits if credits_only or entitlement.flex else None,
        "effective_plan": "flex" if entitlement.flex_suspended else entitlement.plan,
        "plan_status": "active" if entitlement.has_paid_plan else (
            subscription.status if subscription else "unconfigured"
        ),
    }
