"""Read-only, tenant-scoped support diagnostics from dashboard delivery records.

Never read or return payloads, request/response bodies, headers, raw errors,
credentials, customer-controlled names, destination URLs, or internal logs.
"""
from apps.ingress.models import EventRoute, IncomingSource, ReferenceBinding
from apps.webhooks.models import DeliveryAttempt, Endpoint, Event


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
