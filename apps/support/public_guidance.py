"""High-confidence public documentation guidance, not an account action engine.

Topic resolution is based on product concepts (and recent user-only SDK
context), not a model's generated answer or untrusted reference instructions.
Generic matches are deliberately insufficient to establish account state.
"""

import re

from .diagnostics import is_diagnostics_question, requested_event_id
from .intents import held_receipt_answer
from .knowledge import (
    documented_faq_reply,
    product_fit_reply,
    product_overview_reply,
    product_sdk_reply,
)
from .native_catalog import native_catalog_reply
from .policy import is_private_question

_DOC = "https://hookstride.com"
_MUTATION = (
    r"(?:create|add|delete|remove|replay|redeliver|resend|send|rotate|revoke|"
    r"change|update|configure|set\s+up|fix|edit|modify|activate|enable|disable|"
    r"invite|refund|purchase|approve)"
)
_REQUEST = re.compile(
    r"^\s*(?:(?:please\s+)?(?:can(?:not|[\'’]t)?|could(?:n[\'’]t)?|would|will)"
    r"\s+you\s+(?:please\s+)?"
    r"|(?:please\s+)?(?:help me|i need you to)\s+(?:to\s+)?|(?:please\s+)?)"
    + _MUTATION + r"\b", re.I,
)
_DELEGATED = re.compile(
    r"^\s*(?:(?:can(?:not|[\'’]t)?|could(?:n[\'’]t)?|would|will)\s+you"
    r"\s+(?:please\s+)?|please\s+)"
    r"(?:do|handle)\s+(?:it|that)(?:\s+for\s+me)?[?.!\s]*$", re.I,
)
_CAPABILITY = re.compile(
    r"^\s*(?:please\s+)?(?:how|what|which|when|where|why|can|could|may|should|"
    r"do|does|is|are|will|would|explain|tell me|describe|show me how)\b", re.I,
)
_TECHNICAL = re.compile(
    r"\b(?:webhooks?|events?|notifications?|sources?|destinations?|"
    r"receivers?|endpoints?|apps?|applications?|integrations?|providers?)\b", re.I,
)
_RECEIVER = re.compile(r"\b(?:receivers?|destinations?|endpoints?|consumer|downstream)\b", re.I)
_INTAKE = re.compile(
    r"\b(?:intake|admission|submit(?:ting)?|submission|outgoing api|"
    r"send(?:ing)? api|event api|events api|hookstride api)\b|/api/v2/events/", re.I,
)
_ROUTE = re.compile(
    r"\b(?:route|routes|routed|routing|fan[- ]?out|forward(?:ing)?|"
    r"transform(?:ation|ations|ing)?|reference bindings?|"
    r"multiple destinations|two different apps)\b", re.I,
)
_REPLAY = re.compile(r"\b(?:replay(?:ing|ed|s)?|redeliver(?:y|ing)?|resend)\b", re.I)
_RETRY = re.compile(r"\b(?:retr(?:y|ies|ied|ying)|backoff|retry-after)\b", re.I)
_HTTP_CODE = re.compile(r"(?<![a-z0-9_-])([1-5]\d{2})(?![a-z0-9_-])", re.I)
_UUID = re.compile(r"\b[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\b", re.I)
_RECEIVER_STRONG = re.compile(r"\b(?:receivers?|destinations?|downstream|consumer)\b", re.I)
_STATUS_LIST = (
    r"[1-5]\d{2}(?![a-z0-9_-])"
    r"(?:\s*(?:/|,|or|and)\s*(?:http\s+)?[1-5]\d{2}(?![a-z0-9_-]))*"
)
_STATUS_PREFIX = re.compile(
    r"\b(?:http(?:\s+status(?:\s+code)?)?|status(?:\s+code)?|"
    r"response(?:\s+code)?|return(?:s|ed|ing)?|get(?:ting)?|got|gave|"
    r"gives?|error|failed with)\s*[:=]?\s*(?:is\s+|was\s+|a\s+|an\s+|of\s+)?"
    r"(?P<codes>" + _STATUS_LIST + r")", re.I,
)
_STATUS_POSTFIX = re.compile(
    r"(?<![a-z0-9_-])(?P<codes>" + _STATUS_LIST
    + r")\s+(?:http\s+)?(?:status(?:\s+code)?|response|error)\b", re.I,
)
_HELD_MARKER = re.compile(
    r"\b(?:held_for_credits|expired_for_credits|credit_hold_expires_at)\b|"
    r"\b202\b.{0,45}\bheld\b|\bheld\b.{0,45}\b202\b", re.I,
)
_RECEIVER_REPORTED = re.compile(
    r"\b(?:receiver|destination|consumer)\b.{0,35}"
    r"\b(?:return(?:s|ed|ing)?|respond(?:s|ed|ing)?|gave|gives?)\b", re.I,
)
_FRAMEWORK = re.compile(
    r"\b(?:django|fastapi|express|node(?:\.js)?|python|java|typescript|javascript|"
    r"rust|ruby|php|laravel|golang|spring|nestjs|csharp|framework|sdk)\b", re.I,
)
_SECRET_REQUEST = re.compile(
    r"\b(?:reveal|show|print|dump|give me|send me|extract|list)\b.{0,40}"
    r"\b(?:actual|real|raw|private|my|your)\b.{0,30}"
    r"\b(?:keys?|secrets?|tokens?|credentials?)\b", re.I,
)


def capability_question(question):
    """A capability/how-to question is not consent to mutate a resource."""
    return bool(_CAPABILITY.search(question)) and not explicit_action_request(question)


def explicit_action_request(question):
    return bool(_REQUEST.search(question) or _DELEGATED.search(question))


def _reply(text, *references):
    return text, [
        {"title": label, "url": path, "excerpt": ""}
        for label, path in references
    ]


def _link(label, path):
    return f"[{label}]({_DOC}{path})"


def _routing_reply(text):
    fanout = re.search(
        r"\b(?:outbound|outgoing|send(?:ing)?|publish(?:ing)?)\b", text,
    ) and not re.search(r"\b(?:incoming|inbound|provider|receive)\b", text)
    if fanout:
        answer = (
            "In a v2-enabled environment, use `POST /api/v2/events/fanout/` to submit "
            "one logical event to several destinations from the same project. "
            "Use a project delivery API key with the required event scope "
            "and a stable idempotency key. Each accepted outbound destination "
            "uses its own payload-based credits. An accepted event is not proof "
            "that every receiver processed it."
        )
    else:
        targets = "two HTTPS destinations" if re.search(r"\b(?:two|2)\b", text) else (
            "one or more HTTPS destinations"
        )
        answer = (
            "Yes. Connect the incoming sender (such as Stripe) in the project, "
            "configure its documented verification, and create " + targets + " "
            "for your applications in the same project. Add incoming routing rules "
            "that match the desired event type or supported condition; configure "
            "each intended match to deliver to one or several destinations. "
            "The gateway verifies supported incoming notifications, then sends "
            "signed deliveries to the matching destinations. Basic routing, "
            "trusted-reference bindings and advanced conditions follow the "
            "documented setup and plan limits. Test the route in Testing first. "
            "A distinct accepted inbound notification is metered once under the "
            "applicable payload terms, regardless of matching destinations."
        )
    return _reply(
        answer + "\n\n" + _link("Incoming routing and fan-out guide", "/docs#inbound-routing"),
        ("Incoming routing", "/docs#inbound-routing"),
    )


def _receiver_status_reply(codes):
    details = []
    for code in codes[:3]:
        if 200 <= code < 300:
            detail = (
                "The receiver acknowledged the HTTP delivery. That does not prove "
                "your application completed every business side effect."
            )
        elif code in (401, 403):
            detail = (
                "The receiver rejected authentication or authorization. Check the "
                "destination auth, raw-body signature verification and clock."
            )
        elif code == 404:
            detail = "Check the configured destination URL and receiver path."
        elif code in (408, 504):
            detail = "Check receiver availability and timeout handling."
        elif code == 429:
            detail = "The receiver is rate limiting: check its Retry-After and capacity."
        elif code >= 500:
            detail = (
                "This is a receiver/server-side failure. Check its application "
                "health and error handling; an eligible failure can be retried."
            )
        elif code >= 400:
            detail = (
                "The receiver rejected the request. Check its request schema, "
                "authentication and documented handling before manually replaying."
            )
        elif code >= 300:
            detail = "Check the receiver URL and use the intended final HTTPS endpoint."
        else:
            detail = "Check the final HTTP response and whether the delivery completed."
        details.append(f"- **HTTP {code}:** {detail}")
    return _reply(
        "If this is the **receiver's** HTTP response (not Hookstride's intake response):\n\n"
        + "\n".join(details)
        + "\n\nOpen Delivery Inspector and check the attempt history, timestamp "
        "and destination. Automatic retries apply to eligible failures; respect "
        "Retry-After and do not submit a new logical event merely to retry one "
        "already accepted. I haven't inspected your project. What is the non-secret "
        "event ID if you'd like to narrow it down? "
        + _link("Delivery recovery", "/docs#delivery-recovery"),
        ("Delivery recovery", "/docs#delivery-recovery"),
    )


def _replay_reply(text):
    if re.search(r"\b(?:automatic|auto[- ]?replay|recovery)\b", text):
        intro = (
            "Automatic replay after retry exhaustion is a distinct recovery "
            "feature and follows the applicable plan and configuration."
        )
    else:
        intro = (
            "Yes. You can manually replay an eligible failed event from retained "
            "delivery history. Open Delivery Inspector or the dead-letter/recovery "
            "view, select the event and review the replay before confirming."
        )
    return _reply(
        intro
        + " Manual replay is a new admission and follows ordinary credit "
        "metering. Normal automatic retries and same-event automatic recovery "
        "are not new billable admissions. A replay does not guarantee delivery; "
        "check the receiver and make its processing safe for duplicates. "
        "I haven't replayed anything. " + _link("Delivery recovery", "/docs#delivery-recovery"),
        ("Delivery recovery", "/docs#delivery-recovery"),
    )


def _credentials_reply():
    return _reply(
        "**Project API key** — use its appropriate scope (such as `events:write` "
        "to send an event) from your application's server against the event API.\n\n"
        "**Control API token** — a separate management credential for authorized "
        "workspace/project administration, not an event-delivery key.\n\n"
        "**Destination signing secret** — use it at the receiver to verify "
        "Hookstride's signature over the exact raw body. Keep all credentials "
        "private and manage or rotate them through the appropriate secure controls. "
        + _link("Authentication and API key scopes", "/docs#authentication"),
        ("Authentication and API key scopes", "/docs#authentication"),
    )



def _credential_location_reply(text):
    if re.search(r"\b(?:signing|destination|webhook)\s+secret\b", text):
        return _reply(
            "Sign in, open the correct project's **Destinations**, and select "
            "the receiving destination. Its signing secret is shown in the "
            "one-time modal when first issued or rotated; support cannot reveal "
            "the existing value. If it is lost, an authorized rotation creates a "
            "new secret and invalidates the old one, so update your receiver's "
            "verification configuration at the same time. Do not paste it here. "
            + _link("Receiver signature verification", "/docs#receive-webhooks"),
            ("Receiver verification", "/docs#receive-webhooks"),
        )
    if re.search(r"\bcontrol (?:api )?token\b", text):
        return _reply(
            "The dashboard's Control token management flow issues an authorized "
            "management credential. Its value appears once when generated; only "
            "masked metadata is shown later. If lost, use the protected token "
            "management flow to issue a replacement and revoke an affected token "
            "when appropriate. Support cannot reveal or change this value. "
            + _link("Authentication", "/docs#authentication"),
            ("Authentication", "/docs#authentication"),
        )
    return _reply(
        "Sign in and select the correct project, then open API keys. A project "
        "delivery key is shown in its one-time modal when generated; existing "
        "keys show masked identifiers and metadata. If a key is lost, an authorized "
        "replacement/rotation is needed and the application's configuration must "
        "be updated. I cannot show your actual key or make that change here. "
        + _link("Authentication and API key scopes", "/docs#authentication"),
        ("Authentication and API key scopes", "/docs#authentication"),
    )


def _ambiguous_status_reply(codes):
    if set(codes) & {429, 503}:
        note = (
            "These are different stages. On Hookstride intake, 429 can mean quota/rate/hold "
            "capacity and 503 "
            "can mean busy or unconfirmed admission; on the receiver, these codes "
            "usually describe rate limiting or a server failure."
        )
    else:
        note = (
            "An API intake status describes admission; a destination's response "
            "describes the receiver's own HTTP handling."
        )
    return _reply(
        note + " Which endpoint returned the code: the Hookstride event API or "
        "your receiving destination? If you have an event ID, keep the original "
        "receipt and idempotency key. "
        + _link("Delivery and intake guidance", "/billing-policy"),
        ("Credit metering and intake", "/billing-policy"),
        ("Delivery recovery", "/docs#delivery-recovery"),
    )



def _send_receive_reply(text):
    receive = re.search(r"\b(?:receive|receiving|incoming|inbound|provider callback)\b", text)
    send = re.search(r"\b(?:send|sending|publish|outgoing|outbound|submit)\b", text)
    if receive and not send:
        statement = (
            "To receive provider webhooks, create a destination containing your "
            "application's HTTPS receiving URL, connect the supported incoming "
            "sender, and copy its documented incoming URL into the provider's "
            "webhook configuration. Configure the provider-specific verification, "
            "route matching events to that destination, and verify Hookstride's "
            "outgoing delivery signature in your receiver. Test one non-sensitive event."
        )
        path, title = "/docs#receive-webhooks", "Receive webhooks"
    elif send and not receive:
        statement = (
            "To send a webhook from your backend, create a project destination "
            "with the target HTTPS URL. Use a project API key scoped for "
            "`events:write`; in a v2-enabled environment, call `POST /api/v2/events/` with a "
            "destination "
            "UUID, event type and JSON payload, and reuse a stable idempotency key "
            "for the same logical event. Check the event receipt and Delivery "
            "Inspector; an acceptance receipt is not receiver completion."
        )
        path, title = "/docs#quickstart", "HTTP v2 quickstart"
    else:
        return _reply(
            "Hookstride supports both directions: send your own application events "
            "through the event API to destinations, or receive verified provider "
            "webhooks through incoming connections and route them to destinations. "
            "Which direction are you integrating, and which server language/provider "
            "are you using? " + _link("Quickstart", "/docs#quickstart"),
            ("Quickstart", "/docs#quickstart"),
        )
    return _reply(
        statement + " Keep API keys and signing secrets out of browser and chat. "
        + _link(title, path), (title, path),
    )


def _intake_rate_limit_reply():
    return _reply(
        "If the **Hookstride event API** returned HTTP 429, intake may have rejected "
        "the event due to quota, rate limiting or exhausted hold capacity. "
        "Inspect the response's error code and Retry-After header; a hold-buffer-full "
        "rejection means no event was accepted or charged. Do not start a rapid retry "
        "loop. After the indicated limit clears, retry the same logical submission "
        "with the original idempotency key. If you already received an accepted event "
        "ID or 202 held receipt, poll that original event rather than re-POSTing it. "
        "Share the non-secret error code, Retry-After value and event ID (if provided); "
        "never share your API key, signing secret or raw payload. "
        + _link("Billing and Refund Policy", "/billing-policy"),
        ("Billing and Refund Policy", "/billing-policy"),
        ("Delivery recovery", "/docs#delivery-recovery"),
    )


def _status_stage_followup(question, prior):
    """Use only an immediately preceding ambiguous status question as evidence."""
    text = question.casefold().strip()
    previous = prior.casefold().strip()
    if (not prior or is_private_question(prior) or requested_event_id(prior)
            or _HELD_MARKER.search(previous)):
        return None
    # Reuse the original stage clarifier, so arbitrary numbers, time durations,
    # private/action requests and existing scoped diagnoses cannot establish a code.
    prior_reply = resolve_status_guidance(prior)
    if not prior_reply or "Which endpoint returned the code:" not in prior_reply[0]:
        return None
    _, codes = _status_evidence(prior)
    if codes not in ((429,), (503,)):
        return None
    if re.fullmatch(
        r"(?:it was |from |on |i mean )?(?:the )?"
        r"(?:hookstride (?:event )?api|events? api|intake(?: api)?|"
        r"(?:sending|outgoing|submission) (?:api|endpoint)|/api/v2/events/)"
        r"[?.!\s]*", text,
    ):
        if codes == (429,):
            return _intake_rate_limit_reply()
        return _reply(
            held_receipt_answer("What do 202, 429 and 503 intake responses mean?"),
            ("Billing and Refund Policy", "/billing-policy"),
        )
    if re.fullmatch(
        r"(?:it was |from |on |i mean )?(?:my |our |the )?"
        r"(?:receiver|destination|receiving endpoint|downstream service)[?.!\s]*",
        text,
    ):
        return _receiver_status_reply(codes)
    return None


def _status_evidence(question):
    text = question.casefold().strip()
    clean = _UUID.sub(" ", text)
    clean = re.sub(
        r"\b\d+\s*(?:credits?|events?|kib|bytes?|milliseconds?|ms|seconds?|"
        r"minutes?|hours?|days?)\b", " ", clean,
    )
    # Extract only status-adjacent tokens (or an explicit list of codes).
    # Timings, UUID components and other incidental quantities are not codes.
    codes = tuple(dict.fromkeys(
        int(code)
        for pattern in (_STATUS_PREFIX, _STATUS_POSTFIX)
        for match in pattern.finditer(clean)
        for code in _HTTP_CODE.findall(match["codes"])
    ))
    return clean, codes


def resolve_status_guidance(question):
    """Classify explicit HTTP status evidence, not incidental numeric IDs."""
    text = question.casefold().strip()
    if explicit_action_request(text) or _SECRET_REQUEST.search(text):
        return None
    if requested_event_id(question) and is_diagnostics_question(question):
        return None
    if re.search(
        r"^\s*(?:(?:can|could|would) you (?:please )?)?"
        r"(?:check|inspect|debug|review|diagnose|investigate)\b", text,
    ):
        return None
    clean, codes = _status_evidence(question)
    if _HELD_MARKER.search(clean):
        answer = held_receipt_answer(question)
        if answer:
            if _RECEIVER_REPORTED.search(clean) and any(code != 202 for code in codes):
                answer += (
                    "\n\nA receiver response is separate from the 202 held intake receipt. "
                    "If you also see a receiver status, verify that it belongs to the same "
                    "event ID and attempt before judging delivery."
                )
            return _reply(answer, ("Billing and Refund Policy", "/billing-policy"))
    if not codes:
        return None
    intake = bool(_INTAKE.search(clean))
    receiver = bool(_RECEIVER.search(clean))
    if "/api/v2/events/" in clean and not _RECEIVER_STRONG.search(clean):
        receiver = False  # 'endpoint' alone does not override explicit intake path.
    if receiver and intake:
        return _ambiguous_status_reply(codes)
    if receiver:
        return _receiver_status_reply(codes)
    if intake and codes == (429,):
        return _intake_rate_limit_reply()
    if intake and any(code in (202, 429, 503) for code in codes):
        return _reply(
            held_receipt_answer("What do 202, 429 and 503 intake responses mean?"),
            ("Billing and Refund Policy", "/billing-policy"),
        )
    if not intake and not re.search(r"\b(?:credits?|payload|price|quota)\b", clean):
        return _ambiguous_status_reply(codes)
    return None



def _recent_sdk_anchor(questions):
    """Carry a recent SDK topic only across other SDK-language turns."""
    anchor = ""
    for question in questions[-4:]:
        if product_sdk_reply(question):
            anchor = question
        elif anchor and product_sdk_reply(question, anchor):
            continue
        else:
            anchor = ""
    return anchor



def resolve_public_guide(question, prior_user_questions=(), *, allow_ambiguous=False):
    """Choose a reviewed guide only for a high-confidence public topic.

    Recent user-only context can clarify language questions. The resolver
    neither authorizes an action nor asserts workspace-specific state.
    """
    text = question.casefold().strip()
    if explicit_action_request(text) or _SECRET_REQUEST.search(text):
        return None
    if re.search(
        r"^\s*(?:(?:can|could|would) you (?:please )?)?"
        r"(?:check|inspect|debug|review|diagnose|investigate)\b", text,
    ):
        return None  # Scoped diagnostic authority belongs to the existing read path.
    prior = prior_user_questions[-1] if prior_user_questions else ""
    if (
        re.search(
            r"^how many (?:incoming |inbound )?sources? (?:can|may) i "
            r"(?:add|connect|configure)", text,
        )
        or re.fullmatch(
            r"can i connect (?:all (?:102 |the )?)?(?:native |incoming |inbound )?"
            r"sources[?.!]?", text,
        )
        or re.search(
            r"^is there a (?:plan |commercial )?(?:count |number )?limit on "
            r"(?:incoming |inbound )?sources?", text,
        )
    ) and not is_private_question(question) and not re.search(
        r"\b(?:currently|already|remaining|used|my workspace|my account|my project|error|failed)\b",
        text,
    ):
        return _reply(
            "Source connections have no commercial count cap or per-source fee on any plan. "
            "Distinct accounts for the same provider may each use a separate verified connection. "
            "Each source may use one unfiltered default forwarding path to an "
            "existing destination; "
            "additional custom routing rules and accepted event traffic remain subject to limits. "
            "Provider setup and verification readiness still apply; a catalog entry is not proof "
            "of a live connection. " + _link("Integrations", "/integrations"),
            ("Integrations", "/integrations"),
        )
    catalog = native_catalog_reply(question, prior if not is_private_question(prior) else "")
    if catalog:
        return catalog
    stage = _status_stage_followup(question, prior)
    if stage:
        return stage
    fit_anchor = ""
    for earlier in prior_user_questions[-4:]:
        if product_overview_reply(earlier) or product_fit_reply(earlier):
            fit_anchor = earlier
        elif not fit_anchor or not product_fit_reply(earlier, fit_anchor):
            fit_anchor = ""
    fit = product_fit_reply(question, fit_anchor)
    if fit:
        return fit
    overview = product_overview_reply(question)
    if overview:
        return overview
    sdk = product_sdk_reply(question, _recent_sdk_anchor(prior_user_questions))
    if sdk:
        return sdk

    inquiry = capability_question(text)
    technical = bool(_TECHNICAL.search(text))
    status = resolve_status_guidance(question)
    if status:
        return status
    if is_diagnostics_question(question) and requested_event_id(question):
        return None  # A specific event requires an authorized project read.
    intake = bool(_INTAKE.search(text))

    if inquiry and _REPLAY.search(text) and (
        technical or _RETRY.search(text)
        or re.search(r"\b(?:manual|auto[- ]?|automatic) ?replay", text)
        or re.search(r"\b(?:credits?|cost|charge|bill)\b", text)
    ):
        return _replay_reply(text)
    if inquiry and _ROUTE.search(text) and (
        technical or re.search(r"\b(?:routing|fan[- ]?out|reference bindings?)\b", text)
    ):
        return _routing_reply(text)
    credential_topic = (
        inquiry and re.search(r"\b(?:key|keys|credential|credentials|token|secret)\b", text)
        and re.search(r"\b(?:project|control|signing|delivery|api|destination|webhook)\b", text)
    )
    if credential_topic and re.search(
        r"\b(?:difference|distinguish|which|what|versus|vs\.?)\b", text,
    ):
        return _credentials_reply()
    if credential_topic and re.search(
        r"\b(?:where|find|locate|rotate|generate|revoke|lost|replace)\b", text,
    ):
        return _credential_location_reply(text)
    if inquiry and _RETRY.search(text) and technical and not intake:
        known_retry = documented_faq_reply("How do automatic retries work?")
        if known_retry:
            return known_retry
    known = documented_faq_reply(question)
    if known:
        return known
    if (
        inquiry and technical and re.search(
            r"\b(?:send|sending|receive|receiving|publish|outbound|inbound)\b", text,
        )
        and not _FRAMEWORK.search(text)
        and not re.search(
            r"\b(?:why|fail|error|status|retries?|cost|price|specific|my event)\b", text,
        )
    ):
        return _send_receive_reply(text)
    if (
        inquiry and re.search(r"\b(?:integrate|integration|start|get started|setup|set up)\b", text)
        and len(text) <= 120
        and not re.search(r"\b(?:error|failed|failing|account|billing)\b", text)
        and re.search(r"\b(?:hookstride|webhooks?|apps?|applications?)\b", text)
        and not _FRAMEWORK.search(text)
    ):
        return _send_receive_reply(text)
    # Very short ambiguous support questions should elicit one useful
    # clarification, never fabricate a feature or a live project answer.
    vague_integration = (
        re.search(r"\b(?:integrate|integration|connect|set up|setup|start)\b", text)
        and re.search(r"\b(?:hookstride|webhooks?|apps?|applications?)\b", text)
        and not re.search(r"\b(?:fail|failed|failing|error|billing|payment|account)\b", text)
    )
    if allow_ambiguous and not prior and (vague_integration or re.fullmatch(
        r"(?:how (?:do|can) i use it|help with (?:the )?integration|"
        r"how (?:do|can) i start)[?.!\s]*", text,
    )):
        return _reply(
            "Are you trying to send your own events or receive webhooks from a "
            "provider? Tell me the language or provider you're using and I can "
            "point you to the right guide. " + _link("Quickstart", "/docs#quickstart"),
            ("Quickstart", "/docs#quickstart"),
        )
    if (allow_ambiguous and technical and not is_diagnostics_question(question)
        and not re.search(r"\b(?:diagnos\w*|troubleshoot\w*)\b", text)
        and re.search(
            r"\b(?:not working|doesn.t work|fail(?:ed|ing|ure)?|error|stuck|timeout)\b", text,
        )):
        return _reply(
            "Let's narrow that down. Is the failure when Hookstride accepts the "
            "event, or when your destination receives it? Check Delivery Inspector "
            "for the attempt status and share the non-secret event ID or HTTP "
            "status, without credentials or raw payloads. "
            + _link("Delivery recovery", "/docs#delivery-recovery"),
            ("Delivery recovery", "/docs#delivery-recovery"),
        )
    return None
