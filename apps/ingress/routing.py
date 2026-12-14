"""Deterministic routing for verified incoming webhook events."""

from .models import EventRoute, IncomingSource, ReferenceBinding
from .route_conditions import advanced_route_available
from .verification import matches_route


def resolve_destinations(
    source: IncomingSource, event_type: str, payload: dict, reference: str
):
    """Return distinct, active endpoints belonging to the source's project."""
    if source.routing == IncomingSource.Routing.REFERENCE:
        if not reference:
            return set()
        return set(
            ReferenceBinding.objects.filter(
                source=source,
                reference=reference,
                endpoint__is_active=True,
                endpoint__project=source.project,
            ).values_list("endpoint_id", flat=True)
        )

    matches = set()
    advanced_available = None
    for rule in EventRoute.objects.select_related("endpoint").filter(
        source=source,
        is_active=True,
        endpoint__is_active=True,
        endpoint__project=source.project,
    ):
        if rule.condition_pattern and advanced_available is None:
            advanced_available = advanced_route_available(source)
        if matches_route(rule, payload, event_type, advanced_available=advanced_available):
            matches.add(rule.endpoint_id)
    return matches
