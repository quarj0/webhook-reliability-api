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
    "If you're signed in and choose a project, I can also review a **limited, "
    "read-only delivery summary** without viewing payloads or secrets. "
    "What would you like help with?"
)
ACTION_HELP = (
    "I can **guide you** through creating a webhook destination, but I cannot "
    "make account changes from this chat. Open your project dashboard, choose "
    "**Destinations**, then add the HTTPS receiver URL and save it. "
    "For security, only authenticated users with the right permissions can "
    "make changes. I can help troubleshoot any problems along the way."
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
    if re.search(r"\b(?:create|add|set up|configure)\b", text) and re.search(
        r"\b(?:destination|webhook endpoint|receiver)\b", text
    ) and re.search(r"\b(?:for me|on my behalf|in my account|can you)\b", text):
        return ACTION_HELP
    return None
