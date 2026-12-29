"""Deterministic dashboard reads. No project records go to the language model."""
import re
from uuid import UUID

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
    401: "The receiver or its gateway rejected authentication. A paused destination "
         "would not itself return HTTP 401. Check whether the route requires a login or "
         "API token before it reaches the webhook signature verifier.",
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


CHOOSE_EVENT = "Which event from that list? Tell me its position, such as first or second."


_EVENT_ID_PREFIX = re.compile(
    r"(?:hey|please|pls|just|can you|could you|would you|give me|gimme|show me|"
    r"send me|share|tell me|copy|paste|what(?: is|['’]s|s)?|which|remind me of|"
    r"the|its|that|this|my|same|of|for|one|was|is|event['’]?s?|delivery|webhook)"
    r"[\s,]+"
)
_EVENT_ID_SUFFIX = re.compile(
    r"(?:event[_-]?)?(?:id|uuid|identifier)"
    r"(?: (?:please|pls|again|only|of (?:that|the) event|for (?:that|it|this)))?[?.! ]*"
)


def asks_for_event_id(text):
    # Consume each complete filler phrase exactly once. Repeating an
    # ambiguous alternation (e.g. "what is" vs. "what" + "is") allows
    # exponential backtracking on a long rejected question.
    pos = 0
    while prefix := _EVENT_ID_PREFIX.match(text, pos):
        pos = prefix.end()
    return _EVENT_ID_SUFFIX.fullmatch(text, pos) is not None


def follow_event(text, previous):
    # Only continue an event previously reported by this scoped conversation.
    match = re.match(
        r"(?:Latest events in Delivery Inspector, newest first\.\n- |"
        r"I rechecked event |Event ID: )([0-9a-f-]{36})(?: · |$)", previous
    )
    if not match or re.search(
        r"\b(?:latest|last|new|another|billing|pricing|quota|workspace|invite|"
        r"account|sources?|portal|projects?|create|delete|show all|replay all)\b", text
    ):
        return None
    if not asks_for_event_id(text) and not re.search(
        r"\b(?:it|that|this|why|how|what|where|still|again|check|look|tried|"
        r"didn.t|doesn.t|nothing|anything|paused|active|help|fix|same|working|"
        r"auth\w*|signature|token|receiver|logs?|yes|no|[45]\d\d)\b", text
    ):
        return None
    try:
        return UUID(match[1])
    except ValueError:
        return None


def recheck(project, identifier, text):
    if go_history.uses_go_history(project):
        evidence = go_history.support_delivery_evidence(project, identifier, include_endpoint=True)
        event = evidence.get("recent_event")
        endpoint_id = evidence.get("endpoint_id")
        code = evidence.get("last_attempt", {}).get("http_status")
    else:
        row = Event.objects.filter(pk=identifier, endpoint__project=project).first()
        event = {"status": row.status, "attempts": row.attempts.count()} if row else None
        endpoint_id = row.endpoint_id if row else None
        attempt = row.attempts.order_by("-attempt_number").first() if row else None
        code = attempt.status_code if attempt else None
    if not event:
        return "I can no longer find that event in this project's Delivery Inspector."
    if asks_for_event_id(text):
        return f"Event ID: {identifier}"
    count = event["attempts"]
    unit = "attempt" if count == 1 else "attempts"
    result = f"I rechecked event {identifier} · {event['status']} · {count} {unit}."
    if code:
        result += f" The latest response was HTTP {code}."
    endpoint = Endpoint.objects.filter(project=project, pk=endpoint_id).first()
    if endpoint:
        state = "active" if endpoint.is_active else "paused"
        result += f" The destination is currently {state}."
    if code == 401:
        if endpoint:
            headers = ("Webhook-Id, Webhook-Timestamp and Webhook-Signature"
                       if endpoint.signing_protocol == "standard_webhooks"
                       else "X-Webhook-Timestamp and X-Webhook-Signature")
            result += f" Its current signing configuration uses {headers}."
        if "paused" in text:
            return result + (" The 401 means a server answered that attempt. Pausing delivery "
                             "doesn't explain that response. Does the receiving route require "
                             "a separate login or just the webhook signature?")
        if re.search(r"^(?:no|nope|it didn.t|not at all)\b", text):
            return result + (" If the request never reached your handler, start with the "
                             "gateway's access log for this event. Check whether a login rule "
                             "intercepts POST requests before webhook verification.")
        if re.search(r"^(?:yes|yeah|it did)\b", text):
            text += " verifier"
        result += ("\n\nI can't see the receiver's internal logs. Match the attempt time in "
                   "Delivery Inspector to the receiver logs. ")
        if re.search(r"\b(?:signature|secret|hmac|verifier)\b", text):
            return result + ("Verify the exact raw request bytes before parsing JSON. "
                             "Use the signing secret for this destination, never the inbound "
                             "source secret. Does verification run before the 401?")
        return result + ("If the webhook handler never ran, check the gateway or login "
                         "middleware. If it ran, compare its signature verifier with the "
                         "signing method in Destinations. Did the handler receive the request?")
    if code in TIPS:
        return result + " " + TIPS[code]
    return result + " Open Delivery Inspector for the attempt timeline."


def dashboard_reply(question, prior, project, user, section, previous=""):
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
    if previous.startswith("Latest events in Delivery Inspector, newest first."):
        ids = re.findall(r"^- ([0-9a-f-]{36}) · ", previous, re.M)
        position = re.fullmatch(
            r"(?:the |number )?(first|second|third|fourth|fifth|last|#?\d{1,2})"
            r"(?: event| one)?(?: id)?[.?! ]*", text,
        )
        if position and ids:
            label = position[1].lstrip("#")
            places = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
                      "last": len(ids)}
            index = int(label) if label.isdigit() else places[label]
            if not 1 <= index <= len(ids):
                return CHOOSE_EVENT
            previous = "Event ID: " + ids[index - 1]
            text = "event id"
        elif asks_for_event_id(text) and len(ids) > 1:
            return CHOOSE_EVENT
    identifier = (None if "I couldn't verify HTTP" in previous or
                  re.search(r"\b[45]\d\d\b", text) else follow_event(text, previous))
    if identifier:
        try:
            return recheck(project, identifier, text)
        except go_history.GoHistoryUnavailable:
            return "I couldn't recheck that event. Open Delivery Inspector and try again shortly."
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
