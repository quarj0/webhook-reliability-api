"""Deterministic dashboard reads. No project records go to the language model."""
import re

from django.db.models import OuterRef, Subquery

from apps.billing.enterprise_contracts import active_enterprise_contract
from apps.billing.workspace_entitlements import effective_resource_plan
from apps.events import go_history
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import DeliveryAttempt, Endpoint, Event

TIPS = {
    400: "The receiver rejected the request. In Delivery Inspector, compare the attempt's "
         "response with the receiver's validation logs for that event ID. Check required "
         "JSON fields, types and Content-Type. If the body needs changing, correct the "
         "sender or transformation and send a new test. Replaying unchanged data can fail again. "
         "Which field does the receiver flag?",
    404: "The receiving server couldn't find the requested route. In Destinations, check "
         "the host, path, API version and trailing slash against the deployed POST route. "
         "Check proxy path rewrites too. After correcting the route, use Test Webhook Studio "
         "before replaying. Are the failures all on the same destination?",
    401: "Check authentication and signature verification in Destinations.",
    403: "Check the receiver's access rules and firewall logs for the attempt time.",
    429: "Check Retry-After and reduce delivery concurrency in Destinations.",
}


def recent(project, limit):
    if go_history.uses_go_history(project):
        return go_history.support_recent_events(project, limit)
    last = DeliveryAttempt.objects.filter(event_id=OuterRef("pk")).order_by("-attempt_number")
    return list(Event.objects.filter(endpoint__project=project).order_by("-created_at", "-pk")
                .annotate(code=Subquery(last.values("status_code")[:1]))
                .values_list("pk", "status", "code")[:limit])


def dashboard_reply(question, prior, project, user, section):
    text = question.lower().strip()
    if re.search(r"\b(open support|human support|talk to (?:a )?human|contact support)\b", text):
        return ("Select Contact support below to review and send a request. Include the event "
                "ID, status and time, without credentials or raw payloads. Nothing has been sent.")
    if not project:
        return None
    if re.search(r"\b(my role|my workspace|our organization|workspace overview|current session|"
                 r"current project|where am i|my organization)\b", text) and not re.search(
        r"\b(delete|rename|invite|create|change|billing|upgrade|failed)\b", text
    ):
        role = project.account.memberships.get(user=user, is_active=True).role
        sources = IncomingSource.objects.filter(project=project, is_active=True)
        routes = EventRoute.objects.filter(source__in=sources, is_active=True).count()
        destinations = Endpoint.objects.filter(project=project, is_active=True).count()
        plan = ("Custom" if active_enterprise_contract(project.account_id)
                else effective_resource_plan(project.account_id).title())
        return (f"{project.account.name} · {plan} · {project.name}. Your Workspace "
                f"& Team role is **{role}**. In the selected "
                f"{project.environment} project I found {sources.count()} active sources, "
                f"{routes} routes from them and {destinations} active destinations. "
                + (f"You came here from {section}. " if section else "")
                + "Which part should we check together?")
    follow = re.fullmatch(
        r"(?:can't you help me fix that|can you help(?: me)?(?: fix (?:it|that))?|"
        r"how (?:can|do) i fix (?:it|that|this)|why|what next|still failing|check again)[?!. ]*",
        text)
    context = text
    if follow or re.search(r"\b[45]\d\d\b", text):
        for item in prior:
            if re.search(r"\b(events?|deliveries|delivery|attempts?|webhooks?)\b", item, re.I):
                context += " " + item.lower()
                break
            if not follow or not re.search(r"\b[45]\d\d\b", item):
                break
            context += " " + item.lower()
    if not (re.search(r"\b(events?|deliveries|delivery|attempts?|webhooks?)\b", context)
            and re.search(r"\b(last|latest|recent|failed|failing|[45]\d\d)\b", context)):
        return None
    if re.search(r"\b(intake|admission|inbound|incoming|event api|api returned)\b", context):
        return None
    match = re.search(r"\b(?:last|latest|recent) (\d{1,3})\b", context)
    limit = min(10, max(1, int(match[1]))) if match else 1
    reported = re.search(r"\b([45]\d\d)\b", context)
    try:
        rows = recent(project, limit)
    except go_history.GoHistoryUnavailable:
        return "I couldn't verify recent deliveries. Open Delivery Inspector and try again shortly."
    lines = ["Latest events in Delivery Inspector, newest first."] if rows else [
        "I found no events in this project's Delivery Inspector. Check the selected environment "
        "and the sender's intake response."]
    codes = []
    for identifier, status, code in rows:
        detail = "no HTTP response recorded"
        if code and 100 <= code <= 599:
            detail = f"HTTP {code}"
            if code >= 400:
                codes.append(code)
        lines.append(f"- {identifier} · {status} · {detail}")
    if reported and int(reported[1]) not in codes:
        lines.append(f"I couldn't verify HTTP {reported[1]} in these attempts. If that was "
                     "the receiver response, the following checks apply. Was it instead the "
                     "response to your original send request?")
        codes.insert(0, int(reported[1]))
    for code in dict.fromkeys(codes):
        tip = TIPS.get(code) or (
            "Check receiver availability and server logs at the attempt time." if code >= 500
            else "Check the response and receiver logs for this attempt before retrying.")
        lines.append(f"**HTTP {code}** — {tip}")
    if rows and not codes and any(row[1] != "delivered" for row in rows):
        lines.append("Open the event in Delivery Inspector and check its latest attempt "
                     "for a timeout, connection error or pending retry.")
    return "\n".join(lines)
