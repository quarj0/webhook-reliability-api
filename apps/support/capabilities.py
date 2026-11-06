"""Public capability descriptions and scoped delivery troubleshooting.

These replies are deterministic: they do not require model inference, and
cannot execute account actions or reveal raw logs or credentials.
"""

import re

CAPABILITIES_REPLY = (
    "I can help with Hookstride in a few ways:\n\n"
    "- **Getting started:** explain incoming webhooks, destinations, and integrations.\n"
    "- **Delivery troubleshooting:** help investigate failed events and retries.\n"
    "- **Your project:** summarize a recent delivery's status after you sign in and "
    "open the relevant project. I won't expose raw logs or credentials.\n"
    "- **Account setup:** guide you to create or manage destinations. "
    "You must review and confirm any change yourself.\n"
    "- **Billing and account access:** explain published guidance and create "
    "a ticket when a person needs to help.\n\n"
    "What would you like help with?"
)
DIAGNOSTICS_SIGN_IN_REPLY = (
    "I can help troubleshoot delivery failures in a project you can access. "
    "Sign in, open that project's dashboard, and ask me to check its latest delivery. "
    "I can summarize event status, response codes and retry attempts without "
    "sharing private logs, payloads or secrets."
)
DESTINATION_GUIDANCE_REPLY = (
    "I can guide you through adding a destination. Open a project in the "
    "dashboard and use **Add destination** in Support or the Destinations page. "
    "You'll review the HTTPS receiver URL before confirming. "
    "I cannot create destinations without your explicit confirmation."
)

_HELP = re.compile(
    r"^\s*(?:(?:hi|hello|hey|help)(?:[.!?\s]*)|"
    r"(?:how|what)\s+(?:can|could|do|will)\s+you\s+(?:help|do|assist)"
    r"(?:\s+(?:me|with|in|here))?(?:[.!?\s]*)|"
    r"(?:what\s+are\s+your\s+(?:capabilities|features)|"
    r"how\s+can\s+(?:you|hookstride\s+support)\s+help\s+me)"
    r"(?:[.!?\s]*)|"
    r"introduce\s+yourself(?:[.!?\s]*))$",
    re.I,
)
_DIAGNOSTICS = re.compile(
    r"\b(?:debug|diagnos(?:e|is|tic)|investigate|check|review|inspect|analy[sz]e)\b"
    r".{0,80}\b(?:deliver(?:y|ies)|events?|attempts?|failures?|logs?|webhooks?)\b|"
    r"\b(?:why\s+(?:did|has|is|was)\s+(?:my|the)\s+"
    r"(?:event|webhook|destination|delivery).{0,50}(?:fail|pending|retry)|"
    r"latest\s+(?:event|delivery|failure)\s+(?:status|log|diagnos))\b",
    re.I,
)
_DESTINATION_CREATE = re.compile(
    r"\b(?:create|add|set\s*up|configure)\b.{0,50}\b(?:destination|receiver)\b",
    re.I,
)


def is_capabilities_question(question):
    return bool(_HELP.fullmatch(question.strip()))


def is_diagnostics_question(question):
    return bool(_DIAGNOSTICS.search(question))


def is_destination_create_question(question):
    return bool(_DESTINATION_CREATE.search(question))


def diagnostic_summary(status):
    """Explain a known safe status without returning raw delivery log content."""
    event = status.get("recent_event") if status else None
    if not event:
        return (
            "No matching delivery event was found in this project. "
            "Check the selected project and whether any events have been received."
        )

    event_status = str(event["status"])
    if event_status not in {"pending", "delivering", "delivered", "failed"}:
        event_status = "unknown"
    attempts = max(0, min(int(event.get("attempts", 0)), 100000))
    text = (
        f"The latest selected event is **{event_status}** "
        f"after **{attempts}** delivery attempt(s)."
    )
    attempt = status.get("last_attempt")
    if attempt:
        code = attempt.get("http_status")
        if isinstance(code, int) and 100 <= code <= 599:
            text += f" The destination returned HTTP **{code}**."
        reason = attempt.get("reason")
        if reason:
            text += " " + reason
    if event_status == "delivered":
        text += " The receiver accepted this delivery."
    elif event_status in ("pending", "delivering"):
        text += " Delivery is still in progress; check its updated status shortly."
    elif event_status == "failed":
        text += (
            " Check that the receiver is reachable and responds successfully. "
            "Review the event in your project's dashboard for more detail."
        )
    return text


def classify_delivery_attempt(code, error):
    """Only fixed, non-secret descriptions reach the assistant and client."""
    if isinstance(code, int):
        if code in (401, 403):
            return "The receiver rejected authorization; check its authentication setup."
        if code == 404:
            return "The receiver endpoint was not found; check the configured path."
        if code == 429:
            return "The receiver is rate limiting requests."
        if code in (408, 504):
            return "The receiver did not respond in time."
        if 500 <= code <= 599:
            return "The receiver reported a server error."
        if 400 <= code <= 499:
            return "The receiver rejected the request."
    error = str(error or "").lower()
    if "timed out" in error or "timeout" in error:
        return "The request timed out before a successful response."
    if any(term in error for term in ("tls", "ssl", "certificate")):
        return "A TLS connection or certificate problem prevented delivery."
    if any(term in error for term in ("dns", "resolve", "name or service")):
        return "The receiver's hostname could not be resolved."
    if any(term in error for term in ("connection refused", "connecterror", "connection failed")):
        return "Hookstride could not connect to the receiver."
    return "The delivery attempt did not complete successfully."
