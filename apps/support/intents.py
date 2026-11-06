"""Human-friendly, deterministic support replies grounded in actual product capabilities.

Answers here cannot inspect systems, mutate accounts or reveal operational details.
"""
import re

INTRO = (
    "Hi! I'm **Hookstride Support**. I can help you with:\n\n"
    "- **Getting started:** workspaces, projects and supported integrations.\n"
    "- **Webhooks:** destinations, incoming connections, signing and routing.\n"
    "- **Troubleshooting:** delivery statuses, retry behavior and receiver errors.\n"
    "- **Account guidance:** sign-in, MFA and where to find billing information.\n"
    "- **Human assistance:** create a ticket for unresolved, billing or security issues.\n\n"
    "If you're signed in and choose a project, I can help run **safe "
    "delivery diagnostics**, **manage incoming connections**, and **create "
    "destinations** through separate reviewed forms. Every account change "
    "requires explicit confirmation, and I never see raw secrets or payloads. "
    "What would you like help with?"
)
ACTION_HELP = (
    "I can help with destination and incoming connection management. Open the "
    "appropriate project dashboard and use **Add destination** or **Manage "
    "incoming connections** in Support. The form shows exactly what you are "
    "creating, changing or deleting, then requires your **Confirm** click. "
    "I cannot make account changes from a chat instruction alone. Only "
    "signed-in members with the required project role can use these actions. "
    "Any provider credentials stay outside the AI conversation."
)


def canned_answer(question):
    text = question.casefold().strip().rstrip("?! .")
    if re.fullmatch(
        r"(?:hi|hello|hey|good (?:morning|afternoon|evening)|help|"
        r"help me|can you help me|how can you help(?: me)?|"
        r"what can you do|what do you do|what are your capabilities|"
        r"what can i ask(?: you)?|who are you)",
        text,
    ):
        return INTRO
    if re.search(
        r"\b(?:create|add|edit|update|delete|remove|pause|disable|activate)\b",
        text,
    ) and re.search(
        r"\b(?:destination|webhook endpoint|receiver|incoming|connection|source)\b",
        text,
    ):
        return ACTION_HELP
    return None
