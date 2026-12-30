"""Human-friendly, deterministic support replies grounded in actual product capabilities.

Answers here cannot inspect systems, mutate accounts or reveal operational details.
"""
import re

INTRO = (
    "Hi, I'm **Hookstride Support**. I can help you configure destinations, "
    "receive webhooks, send events or troubleshoot a failed delivery. "
    "I can also explain billing and account settings.\n\n"
    "What are you trying to do, and where are you stuck?"
)
CLI_HELP = (
    "Yes! Hookstride has an official command-line interface. Install it with "
    "`uv tool install hookstride-cli` (Python 3.11+). Check your version with "
    "`hookstride --version` and available commands with `hookstride --help`.\n\n"
    "For a production account, open the interactive console with "
    "`hookstride --env production console`. Current releases default to production; "
    "choose the environment explicitly on account commands and use a matching "
    "**Control API token**. Enter the token inside the console with "
    "`auth login`, never in support chat.\n\n"
    "You can inspect projects, destinations, events, delivery activity, "
    "incoming connections, usage and billing. For example, run "
    "`hookstride --env production projects list` or "
    "`hookstride --env production events list --status failed`. "
    "Available create and update commands depend on the installed release. "
    "Use `--env dev` only with development account credentials. "
    "The dashboard also provides delivery replay, exports and protected billing "
    "and credential controls that the CLI does not currently perform."
)
ACTION_HELP = (
    "I can explain how to configure destinations or connections in your "
    "project dashboard. Support cannot make account changes from a chat "
    "instruction. If you are blocked, I can help you create a support ticket."
)

PROJECT_ID_HELP = (
    "Open **Dashboard** to see your projects. Each project card shows its "
    "**Project ID** with a **Copy ID** button. You can also open the project "
    "and copy its ID from the project overview, beside the project details. "
    "You do not need to copy it from the address bar. The Project ID is an "
    "identifier, not an API key or Control API token."
)

SOURCE_ID_HELP = (
    "Open your project in the Hookstride dashboard and select **Connections**. "
    "Under **Connect a sender**, each existing source displays its **Source ID** "
    "with a **Copy ID** button. The selected source's ID also appears under "
    "**Confirm a real delivery**. You do not need to open a separate "
    "source-detail page or look for an ID in the browser URL. "
    "A Source ID is an identifier, not a signing secret; keep the signing "
    "secret private."
)



# Published Billing and Refund Policy, section 3. Keep this answer
# deterministic: accepted events count regardless of delivery outcome.
_USAGE_POLICY_REPLY = (
    "Hookstride's **Billing and Refund Policy (section 3)** counts **newly "
    "accepted events**, not only successful deliveries. An event that is accepted "
    "and later fails delivery still uses **one unit** of your allowance. "
    "Automatic retries and valid idempotent duplicate requests do **not** use "
    "another unit. Manual replays may use an additional unit. Requests rejected "
    "before acceptance do not consume allowance. For incoming webhooks, one "
    "distinct provider notification counts once even if routed to multiple "
    "destinations. Paid plans are prepaid: there is no automatic overage "
    "billing, and event intake is restricted when the applicable allowance or "
    "credits are exhausted. Details: [Billing and Refund Policy, section 3]"
    "(https://hookstride.com/billing-policy)."
)


def _asks_about_event_metering(value):
    text = value.casefold()
    unit = re.search(
        r"\b(?:allowance|quotas?|metering|billable|overages?|"
        r"(?:event\s+)?credits?|usage)\b", text,
    )
    event_context = re.search(
        r"\b(?:events?|deliver(?:y|ies|ed)?|success(?:ful|fully)?|"
        r"fail(?:ed|ure|ures)?|accepted|count(?:ed|s|ing)?|"
        r"consum(?:e|es|ed|ption)|bill(?:ed|ing)?|"
        r"charg(?:e|es|ed|ing)|policy|remain(?:ing)?|"
        r"limit(?:s|ed)?|use[d]?)\b", text,
    )
    billing_rule = re.search(
        r"\b(?:bill(?:ing|ed)?|charg(?:e|es|ed|ing))\b"
        r".{0,70}\b(?:events?|deliver(?:y|ies|ed)?|success|fail|"
        r"allowance|quota|usage|overage|count)\b|"
        r"\b(?:events?|deliver(?:y|ies|ed)?|success|fail|"
        r"allowance|quota|usage|overage|count)\b"
        r".{0,70}\b(?:bill(?:ing|ed)?|charg(?:e|es|ed|ing))\b",
        text,
    )
    return bool((unit and event_context) or billing_rule)


def usage_policy_answer(question, previous_user_question=""):
    """Ground event-metering questions and short follow-ups in the public policy."""
    text = question.casefold().strip()
    direct = _asks_about_event_metering(text)
    followup = (
        _asks_about_event_metering(previous_user_question)
        and bool(re.search(
            r"\b(?:so|then|right|correct|does that mean|"
            r"is that|there is no|are you sure|really|but)\b", text,
        ))
        and bool(re.search(
            r"\b(?:that|this|it|right|correct|only|same|"
            r"polic(?:y|ies)|plociy|true|sure|means?|thta)\b", text,
        ))
        and len(text) <= 175
    )
    if not direct and not followup:
        return None
    if re.search(r"\bonly\b.{0,55}\bsuccess(?:ful|fully)?\b|"
                 r"\bsuccess(?:ful|fully)?\b.{0,55}\bonly\b", text):
        return "No—billing is **not limited to successful deliveries**. " + _USAGE_POLICY_REPLY
    if followup and re.search(r"\b(?:no|not|isn.t|doesn.t)\b", text):
        return (
            "Correct: there is **no policy that counts only successful "
            "deliveries**. " + _USAGE_POLICY_REPLY
        )
    return _USAGE_POLICY_REPLY


_HUMAN_TOPIC = (
    r"(?:billing|pricing|payment|my account|account access|delivery|"
    r"webhooks?|an issue|this issue)"
)
_HANDOFF_LANGUAGE = re.compile(
    r"\b(?:human(?: support| agent)?|support agent|real person|someone to ask|"
    r"talk to a person|talk to someone|speak to a person|ticket|support request)\b", re.I,
)
_DECLINE = re.compile(
    r"\b(?:don['’]t|do not|doesn['’]t|does not|didn['’]t|no need to|"
    r"not looking to|not want|without|only asking|just asking|no ticket)\b", re.I,
)
_HOW_TO = re.compile(
    r"\b(?:how (?:do|can|should) (?:i|we)|what does|what is the meaning|"
    r"what happens if|what if|example|quote|explain|how to)\b", re.I,
)


def declines_or_describes_handoff(question):
    return bool(
        _HANDOFF_LANGUAGE.search(question)
        and (_DECLINE.search(question) or _HOW_TO.search(question)
             or re.search(r'(?:["“][^"”]+["”]|[‘][^’]+[’]|\'[^\']+\')', question))
    )


_HUMAN_TARGET = r"(?:a |an )?(?:real )?(?:person|human(?: agent)?|support agent)"
_HUMAN_REQUEST = re.compile(
    r"(?:please )?(?:"
    r"(?:(?:let me|i (?:want|need|would like) to|can i) )?"
    r"(?:talk|speak|chat) (?:to|with) "
    r"|(?:(?:can|could|would) you )?(?:connect|transfer|route) me (?:to|with) "
    r"|i (?:want|need|would like) )"
    + _HUMAN_TARGET
    + r"(?: about " + _HUMAN_TOPIC + r")?(?:,? please)?"
)

def requests_human_support(question):
    # Whole utterance: do not interpret instructions, incidental language,
    # diagnostic advice, or quoting another person's request as consent.
    if "\n" in question or "\r" in question or declines_or_describes_handoff(question):
        return False
    text = " ".join(question.casefold().strip().rstrip("?.!").split())
    return (
        _HUMAN_REQUEST.fullmatch(text) is not None
        or re.fullmatch(
            r"(?:i )?(?:need|want|would like) (?:someone|a person) "
            r"(?:to ask|to speak to|to talk to)(?: about (?:this|"
            + _HUMAN_TOPIC + r"))?(?:,? please)?", text,
        ) is not None
        or re.fullmatch(
            r"(?:please )?(?:open|create|file|submit) (?:a |the )?"
            r"(?:support ticket|support request)(?: now| please)?", text,
        ) is not None
    )


def canned_answer(question):
    text = question.casefold().strip().rstrip("?! .")
    if (
        re.search(r"\bproject[- ]?(?:id|uuid|identifier)\b|"
                  r"\b(?:id|uuid)\s+(?:for|of)\s+(?:my\s+)?project\b|"
                  r"\bproject['’]s\s+(?:id|uuid)\b", text)
        and re.search(r"\b(?:where|find|locate|get|copy|see|view|show|what)\b", text)
    ):
        return PROJECT_ID_HELP
    if (
        re.search(r"\b(?:source|sender|connection)[- ]?(?:id|uuid|identifier)\b|"
                  r"\b(?:id|uuid)\s+(?:for|of)\s+(?:my\s+)?"
                  r"(?:source|sender|connection)\b", text)
        and re.search(r"\b(?:where|find|locate|get|copy|see|view|show|what)\b", text)
    ):
        return SOURCE_ID_HELP
    if re.search(
        r"\b(?:support|agents?|team)\b.{0,30}\b(?:ready|available|online|staffed)\b", text
    ):
        return (
            "I can help here now. I can't verify whether a human agent is online "
            "or promise a response time. Choose **Talk to a human** to send a request."
        )
    if re.fullmatch(
        r"(?:hi|hello|hey|good (?:morning|afternoon|evening)|help|"
        r"help me|can you help me|how can you help(?: me)?|"
        r"what can you do|what do you do|what are your capabilities|"
        r"what can i ask(?: you)?|who are you)",
        text,
    ):
        return INTRO
    if re.search(
        r"\b(?:local|localhost|locally)\b", text
    ) and re.search(r"\b(?:test|testing|forward|forwarding|webhook)\b", text):
        return (
            "For local webhook forwarding, use your **development** project and "
            "a custom incoming source. Start a local receiver, then run:\n\n"
            "```\n"
            "hookstride --env dev projects list\n"
            "hookstride --env dev projects use PROJECT_UUID\n"
            "hookstride --env dev listen 8000 --path /webhooks --source SOURCE_UUID\n"
            "```\n\n"
            "Sign in with a development Control API token first. The forwarding "
            "feature must be enabled on your development backend. "
            "Do not use production for local tests."
        )
    if re.search(
        r"\bcli\b|command[- ]line|terminal|hookstride\s+console",
        text,
    ):
        return CLI_HELP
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
