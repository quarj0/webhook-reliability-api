"""Scoped delivery diagnostics without exposing raw log entries."""

import re

DIAGNOSTICS_SIGN_IN_REPLY = (
    "I can help troubleshoot delivery failures in a project you can access. "
    "Sign in, open that project's dashboard, and ask me to check its latest delivery. "
    "I can summarize event status, response codes and retry attempts without "
    "sharing private logs, payloads or secrets."
)

_DIAGNOSTICS = re.compile(
    r"\b(?:debug|diagnos(?:e|is|tic)|investigate|check|review|inspect|analy[sz]e)\b"
    r".{0,80}\b(?:deliver(?:y|ies)|events?|attempts?|failures?|logs?|webhooks?)\b|"
    r"\b(?:why\s+(?:did|has|is|was)\s+(?:my|the)\s+"
    r"(?:event|webhook|destination|delivery).{0,50}(?:fail|pending|retry)|"
    r"latest\s+(?:event|delivery|failure)\s+(?:status|log|diagnos))\b",
    re.I,
)


def is_diagnostics_question(question):
    return bool(_DIAGNOSTICS.search(question))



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
    if isinstance(code, int) and 200 <= code <= 299 and not error:
        # An acknowledged delivery is not a transport failure.
        return ""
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
            return "The receiver reported a server failure."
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
