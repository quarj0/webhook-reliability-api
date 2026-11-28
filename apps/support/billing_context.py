"""Read-only allowance facts using the same effective limits as event intake."""

import re

from apps.controlplane.models import AccountMembership
from apps.webhooks.allowances import usage_snapshot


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
        summary = (f"Your workspace has **{facts['flex_credits_remaining']:,} "
                   "Flex event credits remaining**.")
    elif facts["events_remaining"] is None:
        summary = "Your workspace has no configured event cap."
    else:
        window = ("active prepaid Team period(s)"
                  if facts.get("allowance_window") == "prepaid_period"
                  else "current calendar month")
        summary = (
            f"Your workspace has **{facts['events_remaining']:,} event units remaining** "
            f"out of **{facts['event_quota']:,}** for the {window}."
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
