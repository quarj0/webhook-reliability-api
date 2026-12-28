"""Read-only allowance facts using the same effective limits as event intake."""

import re

from apps.controlplane.models import AccountMembership
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import Project


def is_current_billing_query(question):
    """Distinguish a workspace balance read from a general metering question."""
    text = question.casefold()
    if re.search(
        r"\b(?:remain(?:ing|s)?|left|balance|current\s+(?:plan|allowance|usage|credits?))\b",
        text,
    ):
        return True
    return bool(
        re.search(r"\b(?:my|our|selected|this (?:project|workspace|account))\b", text)
        and re.search(r"\b(?:usage|used|allowance|payment history|plan|subscription)\b", text)
        and not re.search(r"\b(?:how does|how much does|what does|costs?|charged|metering)\b", text)
    )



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
    if project.environment != Project.Environment.PRODUCTION:
        return (
            "Testing uses separate accounting. I cannot read a Production allowance "
            "as the balance for a Testing project. Check the selected environment "
            "before reviewing billing.",
            None,
        )
    membership = AccountMembership.objects.filter(
        user=user, account=project.account, is_active=True,
    ).first()
    if membership is None:
        return ("Choose a project you can access to read its allowance.", "select_project")
    facts = usage_snapshot(project)
    if facts.get("schema_version") == 2:
        snapshot = facts["versioned_balance"]
        if not snapshot["available"]:
            return (
                "The verified workspace credit balance is temporarily unavailable. "
                "I cannot infer another plan or remaining credits.",
                "project_actions",
            )
        bands = []
        for lot in snapshot["balances"][:6]:
            policy = (
                "grandfathered event credits" if lot["policy"] == "event-v1"
                else "64 KiB payload units"
            )
            bands.append(
                f"{lot['kind'].title()}: **{lot['remaining']:,}** remaining of "
                f"**{lot['allocated']:,}** {policy}"
            )
        summary = (
            f"The verified workspace plan is **{snapshot['plan'].title()}**. "
            "Separate balances: " + "; ".join(bands) + ". "
            "These units are not interchangeable and are not delivered-event counts."
        )
        if len(snapshot["balances"]) > 6:
            summary += " Review the remaining individual credit lots in billing."
        if not snapshot["runtime_available"]:
            summary += " Current delivery admission readiness could not be verified."
        if re.search(r"\b(?:payment|transaction|receipt|refund)\w*\b", text):
            summary += (
                " The workspace owner can review recorded payments in Project assistance."
                if membership.role == AccountMembership.Role.OWNER
                else " Payment history is restricted to the workspace owner."
            )
        return summary, "project_actions"
    label = facts["effective_plan"]
    window = {
        "calendar_month": "the current calendar month",
        "prepaid_period": "the applicable prepaid period",
        "credits": "the active prepaid credit balance",
    }.get(facts.get("allowance_window"), "the applicable allowance window")
    if facts["allowance_type"] == "credits":
        credits = facts["flex_credits_remaining"]
        summary = (
            f"The selected project's effective workspace has **{credits:,} "
            "Flex event credits remaining**."
            if credits is not None else
            "The effective prepaid credit balance is unavailable."
        )
    elif facts["events_remaining"] is None:
        summary = "No configured event cap is reported for this allowance window."
    else:
        summary = (
            f"The effective allowance for the selected project has "
            f"**{facts['events_remaining']:,} event units remaining** "
            f"out of **{facts['event_quota']:,}** for {window}."
        )
    summary += (
        f" **{facts['events_accepted']:,} events accepted** in this project this "
        f"calendar month. The effective allowance plan is **{label}**. "
        "Accepted-event totals are not delivered-event totals or credit balances; "
        "use the recorded billing terms for the applicable metering unit."
    )
    if re.search(r"\b(?:payment|transaction|receipt|refund)\w*\b", text):
        summary += (
            " The workspace owner can review recorded payments in Project assistance."
            if membership and membership.role == AccountMembership.Role.OWNER
            else " Payment history is restricted to the workspace owner."
        )
    return summary, "project_actions"
