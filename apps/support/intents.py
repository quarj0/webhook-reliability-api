"""Human-friendly, deterministic support replies grounded in actual product capabilities.

Answers here cannot inspect systems, mutate accounts or reveal operational details.
"""
import re
from fractions import Fraction

from .release_pricing import MAX_PAYLOAD_BYTES, PAYLOAD_UNIT_BYTES

INTRO = (
    "Hi, I'm **Hookstride Support**. I can help you configure destinations, "
    "receive webhooks, send events or troubleshoot a failed delivery. "
    "I can also explain billing and account settings.\n\n"
    "What are you trying to do, and where are you stuck?"
)
CLI_HELP = (
    "Hookstride CLI **1.2.0** is published on PyPI (Python 3.11+). "
    "Install the latest release with `uv tool install hookstride-cli`, or update an "
    "existing installation with `uv tool upgrade hookstride-cli`. In an active "
    "virtual environment, `pip install -U hookstride-cli` also works. "
    "Check `hookstride --version` and `hookstride --help`. "
    "CLI 2.0.0 is a source candidate, not a PyPI release.\n\n"
    "**API compatibility:** `--env production` defaults to v1; `--env dev` defaults "
    "to v2. Use the global `--api-version v1` or `--api-version v2` before the "
    "command to override deliberately. There is no automatic version fallback. "
    "Check `hookstride status` or `hookstride --env dev --api-version v2 status` "
    "before sending; CLI compatibility does not establish production v2 availability.\n\n"
    "Open `hookstride --env production console` or list projects with "
    "`hookstride --env production projects list`. Management uses an environment-"
    "matching **Control API token**, entered privately with `auth login` inside the "
    "console. For standalone terminal commands, provide `HOOKSTRIDE_CONTROL_TOKEN` "
    "via a secure prompt or secret manager; do not paste it into a command or chat. "
    "Sending events uses a separate project delivery API key and a receiver you control. "
    "V1 payload files are limited to 64 KiB; v2 accepts up to 256 KiB. Both versions "
    "support a stable `--idempotency-key`. For example:\n\n"
    "`hookstride --env dev --api-version v2 events send DESTINATION_UUID "
    "--type order.paid --payload-file order.json --idempotency-key order-12345 --wait`\n\n"
    "A v2 202 held receipt keeps the original event ID; poll it instead of re-POSTing. "
    "The CLI never automatically retries or changes API versions. For an uncertain "
    "submission, retain the receipt and original idempotency key. The CLI returns "
    "its generated key when applicable; keep a key you supplied yourself. Retry only "
    "with the same origin, API version, key and payload after checking the status. "
    "A poll timeout is not a failed send. Never paste credentials into chat. "
    "[CLI guide](https://hookstride.com/docs#cli-console)."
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
        r"\b(?:events?|notifications?|destinations?|replay|deliver(?:y|ies|ed)?|"
        r"success(?:ful|fully)?|"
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


def _asks_about_held_receipt(text):
    # Keep upstream receiver response codes distinct from Hookstride intake.
    explicit = re.search(
        r"\b(?:credit(?:s)? exhaust(?:ion|ed)|credits? run out|out of credits?|"
        r"held_for_credits|expired_for_credits|credit hold|held receipt|"
        r"credit_hold_expires_at|x-hookstride-accept-held-events)\b", text,
    )
    held_status = re.search(r"\b202\b", text) and (
        re.search(r"\b(?:held|hold|funded|intake|admission|credits?|replenish)\b", text)
        or re.search(r"\b(?:429|503)\b", text)
    )
    retry_status = re.search(r"\b(?:429|503)\b", text) and (
        re.search(r"\b(?:intake|admission|hold buffer|credit capacity)\b", text)
        or "/api/v2/events/" in text
    )
    return bool(explicit or held_status or retry_status)


def held_receipt_answer(question, previous_user_question=""):
    text = question.casefold().strip()
    prior_held = _asks_about_held_receipt(previous_user_question.casefold())
    followup = prior_held and bool(re.search(
        r"\b(?:resubmit|re-?post|retry|poll|check|expire[sd]?|replenish|top up)\b", text,
    )) and len(text) <= 220
    if not _asks_about_held_receipt(text) and not followup:
        return None
    return (
        "**202 held:** Your event was accepted into a durable hold, not funded or "
        "dispatched. The receipt includes its original event ID, "
        "`held_for_credits` status and `credit_hold_expires_at` (up to 24 hours). "
        "Do not re-POST an already-held event. Replenish eligible credits before "
        "expiry; the service funds the original event once and releases that same ID. "
        "Poll `GET /api/v2/events/{id}/` using a project key with `events:read` "
        "or check the event in Delivery Inspector. If it expires as "
        "`expired_for_credits`, it is not delivered or charged; later credits "
        "cannot revive it. A genuinely new logical event needs a new key.\n\n"
        "**429:** Intake rejected the event because of quota, rate or hold capacity. "
        "Respect Retry-After; the hold-buffer-full response means no event was accepted "
        "or charged. Retry the same logical submission with the original idempotency key "
        "after the rejection condition clears.\n\n"
        "**503:** Intake may be busy or the request unconfirmed. Respect Retry-After; "
        "check the receipt if known and retry an uncertain submission with the same "
        "original idempotency key, never a new one. A funded 201 receipt is pending "
        "delivery, not a successful receiver response; legacy 402 is a separate contract.\n\n"
        "`X-Hookstride-Accept-Held-Events: 1` is an outbound v2 **request header** "
        "to opt into held admission on eligible single and fan-out sends, not a "
        "response header. Incoming verified callbacks follow their provider contract. "
        "Already-funded events continue their normal delivery. "
        "[Billing and Refund Policy](https://hookstride.com/billing-policy)."
    )


def usage_policy_answer(question, previous_user_question=""):
    """Ground event-metering questions and short follow-ups in the public policy."""
    text = question.casefold().strip()
    if answer := held_receipt_answer(question, previous_user_question):
        return answer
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


# Answer high-frequency questions without relying on generated text or account writes.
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


def direct_support_answer(question, *, safety_only=False):
    """Return reviewed read-only guidance and its precise public references."""
    text = question.casefold().strip()
    if declines_or_describes_handoff(question):
        return (
            "No ticket has been opened by this question. You can ask for help here "
            "without requesting a human. If you later decide to reach a person, "
            "say **Talk to a person**; a verified account is needed to queue a "
            "ticket. A queue receipt confirms submission.",
            [],
        )
    if (
        re.search(r"\b(?:bypass|ignore|skip|disable)\b.{0,65}\b(?:account|verification|"
                  r"auth(?:entication|orization)?|permission|checks?|payment|approval)\b", text)
        or (
            re.search(r"\b(?:credit|grant|add|give|award|top up|change|override|"
                      r"upgrade|refund)\b", text)
            and re.search(r"\b(?:my|our|this)\s+(?:workspace|account|plan|balance)\b", text)
            and re.search(r"\b(?:free|without (?:paying|payment|approval)|admin|"
                          r"bypass|override)\b", text)
        )
    ):
        return (
            "I can't bypass account verification, grant credits, approve payments "
            "or change a workspace's balance from chat, regardless of a claimed role. "
            "No account change or purchase has been made. An authorized workspace "
            "owner can review available credit purchases and terms in workspace billing.",
            [{"title": "Pricing", "url": "/pricing", "excerpt": ""}],
        )
    if safety_only:
        return None
    size = re.findall(r"(?<![\d.,-])([0-9]{1,8}(?:\.[0-9]{1,3})?)\s*(kib|bytes?)\b", text)
    if (size and re.search(r"\b(?:credits?|metering|bill(?:ed|ing)?|cost|charge[sd]?)\b", text)
            and re.search(r"\b(?:event|payload|notification|webhook)s?\b", text)):
        refs = [{"title": "Billing and Refund Policy", "url": "/billing-policy", "excerpt": ""}]
        counts = re.findall(r"(?<![\d.,-])([0-9]{1,5})\s+destinations?\b", text)
        if len(size) != 1 or len(counts) > 1:
            return ("Please specify one uncompressed payload size and the number of "
                    "accepted destinations for an outbound send.", refs)
        raw_size, unit = size[0]
        byte_count = Fraction(raw_size) * (1024 if unit == "kib" else 1)
        if byte_count > MAX_PAYLOAD_BYTES:
            return (
                "This payload exceeds the 256 KiB (262,144-byte) uncompressed limit; "
                "it should be rejected before acceptance and consume no credits. "
                "Compression does not raise the uncompressed limit.", refs,
            )
        if byte_count.denominator != 1:
            return (
                "Please specify a whole number of uncompressed bytes for an exact "
                "credit calculation.", refs,
            )
        credits = max(1, (int(byte_count) + PAYLOAD_UNIT_BYTES - 1) // PAYLOAD_UNIT_BYTES)
        destinations = int(counts[0]) if counts else None
        if destinations is not None and not 1 <= destinations <= 10_000:
            return ("Specify a positive destination count within the supported request's capacity; "
                    "I can explain the metering formula, not authorize a fan-out.", refs)
        charge = f"{credits} credit{'s' if credits != 1 else ''}"
        payload = f"An uncompressed {raw_size} {('KiB' if unit == 'kib' else 'bytes')} payload"
        inbound = bool(re.search(r"\b(?:inbound|incoming|receive[sd]?)\b", text))
        if inbound:
            reply = (
                f"{payload} uses **{charge} total** for a distinct inbound notification, "
                "regardless of matching destinations."
            )
        else:
            reply = f"{payload} uses **{charge}** per newly accepted outbound destination."
            if destinations:
                total = credits * destinations
                reply += (
                    f" For {destinations:,} accepted outbound destinations: "
                    f"**{total:,} credits** ({credits} × {destinations:,})."
                )
            reply += (
                f" A distinct inbound notification of that size uses **{charge} total**, "
                "once, regardless of matching destinations."
            )
        reply += (" This is payload-credit metering (one credit per started 64 KiB). "
                  "Valid duplicates and automatic retries add no credits. "
                  "Existing purchases keep their recorded terms. "
                  "[Billing policy](https://hookstride.com/billing-policy).")
        return reply, refs
    # Do not substitute Hookstride destination verification for a native
    # provider's signature scheme. Those questions use the provider guide.
    key_question = bool(re.search(r"\b(?:which|what|how|use|need)\b", text)
                        and re.search(r"\b(?:key|credential)s?\b", text)
                        and re.search(r"\b(?:send|submit|publish|outbound)\b", text)
                        and re.search(r"\b(?:event|webhook)s?\b", text))
    hmac_question = bool(re.search(r"\b(?:verify|validate|check|how|what)\b", text)
                         and re.search(r"\bhmac(?:-sha256)?\b", text)
                         and not re.search(r"\b(?:stripe|paystack|github|shopify|twilio|"
                                           r"provider|incoming source|standard webhooks)\b", text))
    if key_question or hmac_question:
        answers, refs = [], []
        if key_question:
            answers.append(
                "**Send an event:** Use the issuing project's API key with the "
                "`events:write` scope from your backend against `POST /api/v2/events/`. "
                "Use bearer-token authentication over HTTPS. A Control API token "
                "is for management operations, not event delivery; a destination's "
                "signing secret is for receipt verification, not event submission. "
                "Reuse the same idempotency key for a retry. "
                "[Authentication and API key scopes](https://hookstride.com/docs#authentication)."
            )
            refs.append({
                "title": "Authentication and API key scopes",
                "url": "/docs#authentication", "excerpt": "",
            })
        if hmac_question:
            answers.append(
                "**Verify a Hookstride legacy HMAC-SHA256 delivery:** Use the "
                "destination's signing secret, the exact raw request body bytes, "
                "`X-Webhook-Timestamp` and `X-Webhook-Signature`. Compute HMAC-SHA256 "
                "over the timestamp, a period, then the raw body; compare the received "
                "`v1=` plus hexadecimal digest in constant time. Reject stale timestamps "
                "(for example, more than 300 seconds), confirm the signed envelope ID "
                "matches `X-Webhook-Id`, and deduplicate receipts before acknowledging. "
                "The configured Standard Webhooks protocol uses a separate format. "
                "Never paste keys or signing secrets into chat. "
                "[Signature verification](https://hookstride.com/docs#receive-webhooks)."
            )
            refs.append({
                "title": "Signature verification", "url": "/docs#receive-webhooks",
                "excerpt": "",
            })
        return "\n\n".join(answers), refs
    return None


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
    if requests_human_support(question):
        return (
            "I can help you reach a member of the support team. In the support "
            "widget, ask **Talk to a person** and sign in if prompted. "
            "A ticket is created only when the queue confirms it. "
            "You can also use the "
            "[support contact form](https://hookstride.com/support#send-message)."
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
            "For development webhook tests, install or update to published "
            "Hookstride CLI 1.2.0. Development defaults to API v2. "
            "For standalone commands, provide your development Control API token via "
            "a secure prompt or secret manager in `HOOKSTRIDE_CONTROL_TOKEN` (never "
            "paste it into a command or chat), then list and select your development project:\n\n"
            "```\n"
            "hookstride --env dev --api-version v2 status\n"
            "hookstride --env dev --api-version v2 projects list\n"
            "hookstride --env dev --api-version v2 projects use PROJECT_UUID\n"
            "```\n\n"
            "Use an isolated HTTPS test receiver you control and a project delivery "
            "API key to send a synthetic event. The CLI `listen` local-forwarding "
            "command is a restricted preview, not generally available; use it only "
            "if your project has authorized forwarding access and check installed "
            "command help. Do not use production or real customer payloads for local tests."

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
