"""Scoped delivery diagnostics without exposing raw log entries."""

import re

from apps.ingress.models import EventRoute, IncomingSource, ReferenceBinding
from apps.webhooks.models import DeliveryAttempt, Endpoint, Event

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


_CONNECTION_DIAGNOSTICS = re.compile(
    r"\b(?:debug|diagnos(?:e|is|tic)|inspect|check|review|list|show|"
    r"status\s+of|how\s+many)\b.{0,80}"
    r"\b(?:incoming|connections?|sources?|routes?|destinations?)\b",
    re.I,
)


def is_connection_diagnostics_question(question):
    return bool(_CONNECTION_DIAGNOSTICS.search(question))


def connection_summary(status):
    """Stable customer-facing health summary; no secret or user input is used."""
    summary = status.get("project_summary") if status else None
    if not summary:
        return DIAGNOSTICS_SIGN_IN_REPLY
    incoming = summary["incoming"]
    destinations = summary["destinations"]
    text = (
        f"This project has **{incoming['active']} active incoming "
        f"connection(s)** and **{incoming['inactive']} inactive**. "
        f"**{incoming['without_active_routing']}** active connection(s) "
        "have no active destination routing. "
        f"There are **{destinations['active']} active destination(s)** "
        f"and **{destinations['inactive']} inactive**."
    )
    if summary["suggestions"]:
        text += "\n\nWhat to check:\n"
        text += "\n".join("- " + item for item in summary["suggestions"])
    return text


def summarize_project(project):
    sources = list(
        IncomingSource.objects.filter(project=project)
        .values("id", "routing", "is_active")
    )
    active = sum(1 for source in sources if source["is_active"])
    inactive = len(sources) - active
    unrouted = 0
    for source in sources:
        if not source["is_active"]:
            continue
        if source["routing"] == "rules":
            has_routing = EventRoute.objects.filter(
                source_id=source["id"], is_active=True, endpoint__is_active=True
            ).exists()
        else:
            has_routing = ReferenceBinding.objects.filter(
                source_id=source["id"], endpoint__is_active=True
            ).exists()
        if not has_routing:
            unrouted += 1

    endpoints = Endpoint.objects.filter(project=project)
    active_destinations = endpoints.filter(is_active=True).count()
    inactive_destinations = endpoints.filter(is_active=False).count()

    events = list(
        Event.objects.filter(endpoint__project=project)
        .order_by("-created_at")
        .values("id", "status", "attempt_count", "created_at")[:5]
    )
    last_attempts = {}
    for event in events:
        attempt = (
            DeliveryAttempt.objects.filter(event_id=event["id"])
            .order_by("-attempt_number")
            .values("status_code", "duration_ms")
            .first()
        )
        last_attempts[event["id"]] = attempt

    recent = [
        {
            "event_id": str(event["id"]),
            "status": event["status"],
            "attempts": event["attempt_count"],
            "last_http_status": (
                last_attempts[event["id"]]["status_code"]
                if last_attempts[event["id"]] else None
            ),
            "last_duration_ms": (
                last_attempts[event["id"]]["duration_ms"]
                if last_attempts[event["id"]] else None
            ),
            "created_at": event["created_at"].isoformat(),
        }
        for event in events
    ]

    advice = []
    if inactive:
        advice.append("Some incoming connections are inactive; review their status.")
    if unrouted:
        advice.append(
            "Some active incoming connections have no active destination route."
        )
    if not active_destinations:
        advice.append("No active destination is available to receive events.")
    failed_http = [
        (last_attempts[event["id"]] or {}).get("status_code")
        for event in events if event["status"] == "failed"
    ]
    if any(code is not None and 400 <= code < 500 for code in failed_http):
        advice.append(
            "A receiver returned HTTP 4xx. Review the endpoint path, POST "
            "handling and signature verification in your receiving application."
        )
    if any(code is not None and 500 <= code < 600 for code in failed_http):
        advice.append(
            "A receiver returned HTTP 5xx. Check the receiving application's "
            "availability before retrying."
        )
    if any(code is None for code in failed_http):
        advice.append(
            "A failed delivery received no HTTP response. Check the receiver's "
            "reachability and HTTPS configuration."
        )
    return {
        "incoming": {
            "total": len(sources),
            "active": active,
            "inactive": inactive,
            "without_active_routing": unrouted,
        },
        "destinations": {
            "active": active_destinations,
            "inactive": inactive_destinations,
        },
        "recent_deliveries": recent,
        "suggestions": advice,
    }
