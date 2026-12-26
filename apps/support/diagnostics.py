"""Scoped delivery diagnostics without exposing raw log entries."""

import re
from uuid import UUID

from apps.webhooks.models import Project

DIAGNOSTICS_SIGN_IN_REPLY = (
    "I can help troubleshoot a failing event, but I cannot inspect its actual "
    "delivery without verified project access. Sign in to check the Delivery "
    "Inspector, and share the non-secret event ID, receiver HTTP status or "
    "approximate UTC time. Common causes include an unreachable receiver, "
    "an invalid signature or authentication, rate limits, or a receiver timeout. "
    "Do not share credentials or raw payloads."
)

DIAGNOSTICS_PROJECT_REPLY = (
    "Which project should I check? Include its exact name or project ID in your request, "
    "or ask from that project's dashboard."
)
DIAGNOSTICS_NO_PROJECT_REPLY = (
    "I couldn't find an active project you can access to check for deliveries."
)
DIAGNOSTICS_UNAVAILABLE_REPLY = (
    "I couldn't verify delivery history right now. "
    "Try again shortly or open Delivery Inspector in the project dashboard."
)

# An explicit marker avoids guessing that arbitrary words are a resource name.
_PROJECT_LABEL = re.compile(
    r'\b(?:in|for)\s+(?:the\s+)?project\s+'
    r'(?:"([^"\n]{1,120})"|([^\n]{1,120}))\s*[?.!]?\s*$',
    re.I,
)


def infer_diagnostic_project(user, question):
    """Resolve only a unique, currently visible project; no search for guests."""
    if not getattr(user, "is_authenticated", False):
        return None, DIAGNOSTICS_SIGN_IN_REPLY
    projects = Project.objects.filter(
        is_active=True, account__is_active=True,
        account__memberships__user=user, account__memberships__is_active=True,
    ).select_related("account").distinct()
    label_match = _PROJECT_LABEL.search(question)
    if label_match:
        quoted, plain = label_match.groups()
        label = (quoted if quoted is not None else plain.strip().rstrip("?.!")).strip()
        try:
            project_id = UUID(label)
        except ValueError:
            projects = projects.filter(name__iexact=label)
        else:
            projects = projects.filter(pk=project_id)
    eligible = list(projects.order_by("pk")[:2])
    if len(eligible) == 1:
        return eligible[0], None
    if label_match or eligible:
        return None, DIAGNOSTICS_PROJECT_REPLY
    return None, DIAGNOSTICS_NO_PROJECT_REPLY


_DIAGNOSTICS = re.compile(
    r"\b(?:debug|diagnos(?:e|is|tic)|investigate|check|review|inspect|analy[sz]e)\b"
    r".{0,80}\b(?:deliver(?:y|ies)|events?|attempts?|failures?|logs?|webhooks?)\b|"
    r"\btroubleshoot(?:ing)?\b.{0,60}\b(?:events?|webhooks?)\b|"
    r"\b(?:why\s+(?:did|has|is|was)\s+(?:my|the)\s+"
    r"(?:event|webhook|destination|delivery|receiver).{0,50}"
    r"(?:fail(?:s|ed|ing|ures?)?|pending|retr(?:y|ies|ied|ying))|"
    r"latest\s+(?:event|delivery|failure)\s+(?:status|log|diagnos))\b",
    re.I,
)


def diagnostic_intent_text(question):
    """Treat a trailing explicit project label as data, not a request."""
    match = _PROJECT_LABEL.search(question)
    return question[:match.start()].rstrip() if match else question


def is_diagnostics_question(question):
    return bool(_DIAGNOSTICS.search(diagnostic_intent_text(question)))



def requested_event_id(question):
    """Recognize a specifically labelled event UUID, never an arbitrary UUID."""
    match = re.search(
        r"\bevent(?:\s+(?:id|uuid))?\s*[:=]?\s*"
        r"([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})\b", question, re.I,
    )
    return UUID(match[1]) if match else None


def needs_specific_event_id(question):
    text = diagnostic_intent_text(question)
    return bool(
        (re.search(r"\b(?:my|the|this|that)\s+(?:failed\s+)?(?:events?|webhooks?)\b",
                   text, re.I) or re.search(r"\btroubleshoot(?:ing)?\b", text, re.I))
        and not re.search(r"\b(?:latest|most recent|last)\b", text, re.I)
    )


DIAGNOSTICS_EVENT_ID_REPLY = (
    "Which event should I check? Share its non-secret event ID from Delivery Inspector. "
    "If you can see the receiver's HTTP status or timestamp, include that too. "
    "Until then I cannot tell what caused this exact failure; check receiver "
    "reachability, signing configuration, rate limits and timeout history."
)

def diagnostic_summary(status):
    """Explain a known safe status without returning raw delivery log content."""
    event = status.get("recent_event") if status else None
    if not event:
        return (
            "No matching delivery event was found in this project. "
            "Check the event ID and whether any deliveries have been recorded."
        )

    event_status = str(event["status"])
    if event_status not in {"pending", "delivering", "delivered", "failed"}:
        event_status = "unknown"
    attempts = max(0, min(int(event.get("attempts", 0)), 100000))
    text = (
        f"The matching delivery is **{event_status}** "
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
