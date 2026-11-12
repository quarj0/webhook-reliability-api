"""Read-only allowance facts using the same effective limits as event intake."""

import re

from django.conf import settings
from django.utils import timezone

from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.webhooks.models import UsageMonthly
from apps.webhooks.usage import current_period_start


def usage_snapshot(project):
    period = current_period_start()
    row = UsageMonthly.objects.filter(project=project, period_start=period).first()
    accepted = row.events_ingested if row else 0
    subscription = ProjectSubscription.objects.filter(project=project).first()
    direct = bool(subscription and subscription.provider == ProjectSubscription.Provider.DIRECT)
    flex = bool(direct and subscription.plan_code == "flex")
    active = bool(subscription and subscription.status == ProjectSubscription.Status.ACTIVE)
    quota = project.monthly_event_quota
    effective_plan = subscription.plan_code if subscription else "free"
    if (
        direct
        and not flex
        and (
            not active
            or (
                subscription.current_period_end
                and subscription.current_period_end <= timezone.now()
            )
        )
    ):
        quota = settings.CONTROL_DEFAULT_EVENT_QUOTA
        effective_plan = "free"
    credits = (
        max(0, int((subscription.metadata or {}).get("flex_credits", 0))) if flex and active else 0
    )
    return {
        "period_start": period.isoformat(),
        "events_accepted": accepted,
        "allowance_type": "credits" if flex else "monthly",
        "event_quota": None if flex else quota,
        "events_remaining": None if flex or quota is None else max(0, quota - accepted),
        "flex_credits_remaining": credits if flex else None,
        "effective_plan": effective_plan,
        "plan_status": subscription.status if subscription else "unconfigured",
    }


def verified_read_reply(question, project, user):
    text = question.casefold()
    billing = bool(
        re.search(r"\b(?:billing|plan|credits?|allowance|quota|payments?|subscription)\b", text)
    )
    remaining = bool(
        re.search(
            r"\b(?:remain(?:ing|s)?|left|balance|used|usage|how many|show|check|read|current)\b",
            text,
        )
    )
    if billing and re.search(
        r"\b(?:buy|purchase|upgrade|downgrade|cancel|deactivate|promote|subscribe|"
        r"verify payment|add credits)\b",
        text,
    ):
        return (
            "Billing is read-only in Support. I can explain your current plan, usage, "
            "remaining allowance or credits, and permitted payment history. "
            "Purchases, plan changes, payment verification and refunds "
            "use their protected billing flows.",
            None,
        )
    event_balance = (
        re.search(r"\b(?:events?|units?)\b", text)
        and re.search(r"\b(?:remain(?:ing|s)?|left|balance)\b", text)
    )
    if not ((billing and remaining) or event_balance):
        return None
    if project is None:
        return (
            "Choose a project you can access, then I can check its current allowance and usage.",
            "select_project",
        )
    facts = usage_snapshot(project)
    label = facts["effective_plan"]
    if facts["allowance_type"] == "credits":
        summary = (f"Your selected project has **{facts['flex_credits_remaining']:,} "
                   "Flex event credits remaining**.")
    elif facts["events_remaining"] is None:
        summary = "Your selected project has no configured monthly event cap."
    else:
        summary = (
            f"Your selected project has **{facts['events_remaining']:,} event units remaining** "
            f"out of **{facts['event_quota']:,}** for the current calendar month."
        )
    summary += (
        f" **{facts['events_accepted']:,} events accepted** this month. "
        f"The effective allowance plan is **{label}**; these are accepted-event "
        "units, not delivered-event totals."
    )
    membership = AccountMembership.objects.filter(
        user=user, account=project.account, is_active=True
    ).first()
    if re.search(r"\b(?:payment|transaction|receipt|refund)\w*\b", text):
        summary += (
            " The workspace owner can review recorded payments in Project assistance."
            if membership and membership.role == AccountMembership.Role.OWNER
            else " Payment history is restricted to the workspace owner."
        )
    return summary, "project_actions"
