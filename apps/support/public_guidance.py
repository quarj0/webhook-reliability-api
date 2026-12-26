"""High-confidence public documentation guidance, not an account action engine.

Topic resolution is based on product concepts (and recent user-only SDK
context), not a model's generated answer or untrusted reference instructions.
Generic matches are deliberately insufficient to establish account state.
"""

import re

from .intents import held_receipt_answer
from .knowledge import documented_faq_reply, product_overview_reply, product_sdk_reply

_DOC = "https://hookstride.com"
_MUTATION = (
    r"(?:create|add|delete|remove|replay|redeliver|resend|send|rotate|revoke|"
    r"change|update|configure|activate|enable|disable|invite|refund|purchase|approve)"
)
_REQUEST = re.compile(
    r"^\s*(?:(?:please\s+)?(?:can|could|would|will)\s+you\s+(?:please\s+)?"
    r"|(?:please\s+)?(?:help me|i need you to)\s+(?:to\s+)?|(?:please\s+)?)"
    + _MUTATION + r"\b", re.I,
)
_CAPABILITY = re.compile(
    r"^\s*(?:please\s+)?(?:how|what|which|when|where|why|can|could|may|should|"
    r"do|does|is|are|will|would|explain|tell me|describe)\b", re.I,
)
_TECHNICAL = re.compile(
    r"\b(?:webhooks?|events?|notifications?|sources?|destinations?|"
    r"receivers?|endpoints?|apps?|applications?|integrations?|providers?)\b", re.I,
)
_RECEIVER = re.compile(r"\b(?:receivers?|destinations?|endpoints?|consumer|downstream)\b", re.I)
_INTAKE = re.compile(
    r"\b(?:intake|admission|submit(?:ting)?|submission|outgoing api|"
    r"send(?:ing)? api|hookstride api)\b|/api/v2/events/", re.I,
)
_ROUTE = re.compile(
    r"\b(?:route|routes|routed|routing|fan[- ]?out|forward(?:ing)?|"
    r"transform(?:ation|ations|ing)?|reference bindings?|"
    r"multiple destinations|two different apps)\b", re.I,
)
_REPLAY = re.compile(r"\b(?:replay(?:ing|ed|s)?|redeliver(?:y|ing)?|resend)\b", re.I)
_RETRY = re.compile(r"\b(?:retr(?:y|ies|ied|ying)|backoff|retry-after)\b", re.I)
_HTTP_CODE = re.compile(r"(?<!\d)([1-5]\d{2})(?!\d)")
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
    return bool(_CAPABILITY.search(question)) and not bool(_REQUEST.search(question))


def explicit_action_request(question):
    return bool(_REQUEST.search(question))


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
            "For outgoing fan-out, use `POST /api/v2/events/fanout/` to submit "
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
            "both destinations as matches if they should each receive it. "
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
        "**Project API key:** use its appropriate scope (such as `events:write` "
        "to send an event) from your application's server against the event API.\n\n"
        "**Control API token:** a separate management credential for authorized "
        "workspace/project administration, not an event-delivery key.\n\n"
        "**Destination signing secret:** use it at the receiver to verify "
        "Hookstride's signature over the exact raw body. Keep all credentials "
        "private and manage or rotate them through the appropriate secure controls. "
        + _link("Authentication and API key scopes", "/docs#authentication"),
        ("Authentication and API key scopes", "/docs#authentication"),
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
            "`events:write`, call `POST /api/v2/events/` with a destination "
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
    overview = product_overview_reply(question)
    if overview:
        return overview
    prior = prior_user_questions[-1] if prior_user_questions else ""
    sdk = product_sdk_reply(question, _recent_sdk_anchor(prior_user_questions))
    if sdk:
        return sdk

    inquiry = capability_question(text)
    technical = bool(_TECHNICAL.search(text))
    codes = tuple(dict.fromkeys(int(code) for code in _HTTP_CODE.findall(text)))
    receiver, intake = bool(_RECEIVER.search(text)), bool(_INTAKE.search(text))

    # Explicit status/cause questions have precedence over generic retries or
    # routing. Do not treat a receiver's status as an intake status.
    if codes and receiver and intake and inquiry:
        return _reply(
            "A receiver's HTTP status and Hookstride intake status describe different "
            "stages. Intake confirms or rejects admission; the receiver's code is "
            "recorded in delivery attempts. Which endpoint returned the status, "
            "the Hookstride event API or your destination? "
            + _link("Delivery and intake guidance", "/docs#credit-metering"),
            ("Credit metering and intake", "/docs#credit-metering"),
            ("Delivery recovery", "/docs#delivery-recovery"),
        )
    status_context = bool(re.search(
        r"\b(?:http|status|code|response|returns?|returned|got|gave)\b", text,
    ))
    if codes and receiver and (inquiry or status_context):
        return _receiver_status_reply(codes)
    if (codes and intake and (inquiry or status_context)
            and any(code in (202, 429, 503) for code in codes)):
        return _reply(
            held_receipt_answer("What do 202, 429 and 503 intake responses mean?"),
            ("Credit metering and continuity", "/docs#credit-metering"),
        )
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
    if inquiry and re.search(r"\b(?:key|keys|credential|credentials|token|secret)\b", text):
        if re.search(r"\b(?:difference|distinguish|which|what|versus|vs\.?)\b", text) and (
            re.search(r"\b(?:project|control|signing|delivery|api)\b", text)
        ):
            return _credentials_reply()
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
    if allow_ambiguous and not prior and re.fullmatch(
                    r"(?:how (?:do|can) i use it|help with (?:the )?integration|"
                    r"how (?:do|can) i start)[?.!\s]*", text):
        return _reply(
            "Are you trying to send your own events or receive webhooks from a "
            "provider? Tell me the language or provider you're using and I can "
            "point you to the right guide. " + _link("Quickstart", "/docs#quickstart"),
            ("Quickstart", "/docs#quickstart"),
        )
    return None
