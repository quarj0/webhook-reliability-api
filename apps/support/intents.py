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
    "Hookstride has an official command-line interface. Install it with "
    "`uv tool install hookstride-cli` (Python 3.11+). Check your installed "
    "version with `hookstride --version` and commands with `hookstride --help`. "
    "See the [CLI guide](https://hookstride.com/docs/cli) for API version "
    "compatibility and installation options.\n\n"
    "Open the interactive console with `hookstride --env production console`. "
    "Use an environment-matching **Control API token**, entered privately with "
    "`auth login`. Select your project, then inspect destinations, events, "
    "delivery activity, routing or billing. For example, run "
    "`hookstride --env production projects list`. For test sends, use a project "
    "delivery key and a receiver you control. A v2 CLI can reuse the original "
    "`--idempotency-key` on retries; check installed command help. "
    "Never paste credentials into support chat or blindly resubmit a send. "
    "Use `--env dev` only with development credentials."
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



# Keep usage advice deterministic. The terms recorded for an actual purchase,
# rather than marketing copy or a model guess, govern the customer's balance.
_USAGE_POLICY_REPLY = (
    "Hookstride's **Billing and Refund Policy** counts **newly accepted events**, "
    "not only successful deliveries. Under payload-credit terms, each started "
    "64 KiB of uncompressed payload uses one credit (minimum one, maximum "
    "four credits for a 256 KiB payload). Existing purchases keep their "
    "recorded metering terms. Automatic retries, same-event automatic recovery "
    "and valid idempotent duplicates use no additional credits. Manual replay "
    "follows normal admission metering. Outbound fan-out meters each accepted "
    "destination; a distinct inbound notification meters once. Requests rejected "
    "before acceptance use no credits. There is no automatic overage charge. "
    "Already-funded deliveries continue; eligible new events can receive a "
    "bounded credit hold for up to 24 hours under the held-receipt contract. "
    "Expiry does not deliver or charge the event. See the "
    "[Billing and Refund Policy](https://hookstride.com/billing-policy)."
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
    if re.search(
        r"\b(?:credit(?:s)? exhaust(?:ion|ed)|credits? run out|out of credits?|"
        r"held_for_credits|expired_for_credits|credit hold|held receipt)\b", text,
    ):
        return (
            "Funded deliveries keep running when credits run out. Eligible v2 "
            "submissions can receive HTTP 202 with **held_for_credits** and "
            "an expiry up to 24 hours under the negotiated hold contract. "
            "202 is not funded delivery. Replenishment before expiry funds the "
            "original event once; an expired hold is not sent or charged. "
            "If new intake or a hold cannot be accepted, v2 returns a retryable "
            "rejection such as HTTP 429 (full capacity/quota; respect Retry-After) "
            "or 503 (temporarily busy). Legacy HTTP 402 is separate. "
            "Reuse the original idempotency key when retrying an uncertain submission. "
            "[Billing and Refund Policy](https://hookstride.com/billing-policy)."
        )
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


_HUMAN_TARGET = r"(?:a |an )?(?:real )?(?:person|human(?: agent)?|support agent)"
_HUMAN_REQUEST = re.compile(
    r"(?:please )?(?:"
    r"(?:(?:let me|i (?:want|need|would like) to|can i) )?"
    r"(?:talk|speak|chat) (?:to|with) "
    r"|(?:(?:can|could|would) you )?(?:connect|transfer|route) me (?:to|with) "
    r"|i (?:want|need|would like) )"
    + _HUMAN_TARGET
    + r"(?: about (?:billing|pricing|payment|my account|account access|delivery|"
    r"webhooks?|an issue|this issue))?(?:,? please)?"
)

def requests_human_support(question):
    # Whole utterance: do not interpret instructions, incidental language,
    # diagnostic advice, or quoting another person's request as consent.
    if "\n" in question or "\r" in question:
        return False
    text = " ".join(question.casefold().strip().rstrip("?.!").split())
    return (
        _HUMAN_REQUEST.fullmatch(text) is not None
        or re.fullmatch(
            r"(?:i )?(?:need|want|would like) (?:someone|a person) "
            r"(?:to ask|to speak to|to talk to|to ask about this)(?:,? please)?", text,
        ) is not None
        or re.fullmatch(
            r"(?:please )?(?:open|create|file|submit) (?:a |the )?"
            r"(?:support ticket|support request)(?: now| please)?", text,
        ) is not None
    )


def canned_answer(question):
    if requests_human_support(question):
        return (
            "Use the [support contact form](https://hookstride.com/support#send-message) "
            "to reach a person, or request a human in the verified support widget. "
            "A ticket is created only when the request is confirmed by the support queue."
        )
    text = question.casefold().strip().rstrip("?! .")
    if re.fullmatch(
        r"(?:please )?(?:submit|send|file|open|create) (?:the |this )?request(?: now)?", text,
    ):
        return (
            "I haven’t submitted a new ticket. To request a person, say "
            "**Talk to a person** or use the "
            "[support contact form](https://hookstride.com/support#send-message)."
        )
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
            "or promise a response time. If you’d like to reach the team, "
            "ask me to help open a support request."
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
            "Sign in with a development Control API token first. Check your project’s "
            "documented forwarding mode. "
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
