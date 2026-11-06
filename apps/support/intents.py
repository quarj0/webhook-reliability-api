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
    "If you're signed in and choose a project, you can **run safe diagnostics**, "
    "**manage incoming connections**, and **create destinations** from separate "
    "forms that require your confirmation. I never make changes merely because "
    "someone asks in chat, and I don't view payloads or secrets. "
    "What would you like help with?"
)
ACTION_HELP = (
    "I can help you manage connections and create destinations when you're "
    "signed in to the right project. Open its dashboard, then use the Support "
    "panel's **Manage incoming connections** or **Create a destination** form. "
    "You'll review the exact details and click **Confirm** before anything "
    "changes. I cannot execute account changes from a chat message alone, "
    "and provider secrets stay outside the AI conversation."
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
