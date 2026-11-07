"""Human-friendly, deterministic support replies grounded in actual product capabilities.

Answers here cannot inspect systems, mutate accounts or reveal operational details.
"""
import re

INTRO = (
    "Hi! I'm **Hookstride Support**. I can help you configure destinations "
    "and incoming connections, understand delivery failures and retries, "
    "and navigate workspaces, authentication, billing and the CLI.\n\n"
    "In a selected project, I can also check destination and connection counts, "
    "review safe delivery diagnostics, and prepare configuration changes for "
    "your confirmation. I can't read signing secrets or change account settings "
    "just because someone asks in chat.\n\n"
    "If you'd rather speak to a person, I can open a support ticket and link "
    "this conversation. What would you like to do?"
)
ACTION_HELP = (
    "Yes. I can help prepare a destination or connection change in the selected "
    "project. Open a project dashboard, then ask me what you want to configure. "
    "I'll open a reviewable form, and you'll confirm before anything changes."
)


CLI_HELP = (
    "Yes! Hookstride has a command-line interface. Install the published "
    "package with `uv tool install hookstride-cli` (Python 3.11+), then run "
    "`hookstride --version`, `hookstride --help`, or "\n    "`hookstride --env production console`.\n\n"
    "From the terminal you can inspect projects, destinations, events, "
    "delivery statistics, incoming connections and billing. Your installed "
    "version determines which create or update commands are available. "
    "For production, pass `--env production` on account commands and use a "\n    "**Control API token** from that same environment; "
    "never paste it into this chat. You can also run "\n    "`hookstride --env production projects list` "
    "or `hookstride --env production events list --status failed` to get started. "\n    "Choose `--env dev` only for a development account."
)


def canned_answer(question):
    text = question.casefold().strip().rstrip("?! .")
    if re.search(
        r"\b(?:cli|command[- ]line|terminal (?:tool|client|interface)|"
        r"hookstride-cli)\b",
        text,
    ):
        return CLI_HELP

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
    if re.search(
        r"\b(?:what|how)\b.{0,25}\b(?:can|could) you help(?: me)?(?: do)?\b",
        text,
    ):
        return INTRO
    if re.search(
        r"\b(?:you (?:can'?t|cannot|don't) help|"
        r"can'?t you help|can you help (?:at all|with anything)|"
        r"so (?:you )?(?:cannot|can't) help|"
        r"what (?:else|more) can you do|"
        r"how are you able to help)\b",
        text,
    ):
        return INTRO
    return None
