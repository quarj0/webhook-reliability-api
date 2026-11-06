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
    "I can help you create a webhook destination. Open the relevant project "
    "and choose **Add destination** in Support, or use the Destinations page. "
    "You'll review the name and HTTPS receiver URL before explicitly confirming. "
    "Only signed-in members with the required permissions can create one. "
    "I cannot make account changes from a chat instruction alone."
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
