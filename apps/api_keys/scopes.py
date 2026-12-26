"""Canonical scope vocabulary and explicitly audited legacy Django actions."""

from rest_framework.exceptions import PermissionDenied

SCOPE_CATALOG_VERSION = 2
SCOPE_DESCRIPTIONS = {
    "events:write": "Submit outgoing events and fan-out deliveries.",
    "events:read": "Read event and delivery history.",
    "events:replay": "Replay eligible events.",
    "destinations:read": "Read destination configuration.",
    "destinations:write": "Create or update destination configuration.",
    "sources:read": "Read incoming source configuration.",
    "sources:write": "Create or update incoming source configuration.",
    "routes:read": "Read routing rules and reference bindings.",
    "routes:write": "Create or update routing rules and reference bindings.",
    "metrics:read": "Read delivery and ingestion metrics.",
    "alerts:read": "Read project alert configuration and activity.",
    "alerts:write": "Manage project alert configuration.",
    "usage:read": "Read project and usage information.",
}

# Presentation metadata only. Scope identifiers and authorization semantics are unchanged.
SCOPE_LABELS = {
    "events:write": ("Send webhook events", "Events & delivery"),
    "events:read": ("Read events and delivery history", "Events & delivery"),
    "events:replay": ("Replay failed or historical events", "Events & delivery"),
    "destinations:read": ("View destinations", "Destinations"),
    "destinations:write": ("Create and update destinations", "Destinations"),
    "sources:read": ("View inbound sources", "Inbound sources"),
    "sources:write": ("Create and update inbound sources", "Inbound sources"),
    "routes:read": ("View routing rules", "Routing"),
    "routes:write": ("Manage routing rules and bindings", "Routing"),
    "metrics:read": ("View delivery and intake metrics", "Observability"),
    "alerts:read": ("View alerts", "Alerts"),
    "alerts:write": ("Manage alerts", "Alerts"),
    "usage:read": ("View project and quota usage", "Project & quota"),
}

# Runtime validation for fenced rollout fixtures. Not public catalog entries
# and not available for issuance. Unsupported operations stay absent.
STAGED_PROJECT_SCOPES = frozenset({
    "secrets:rotate", "transforms:write", "events:bulk-replay", "events:export",
    "destinations:test",
})


# No wildcard, write-to-read implication, implicit HEAD mutation or generic
# path-prefix match. Registration-key issuance remains legacy-only.
# Staged sensitive methods require their own exact operation grant.
DJANGO_ROUTE_SCOPES = {
    # Dedicated v2 project-token routes, not user/session or legacy grants.
    "project-key-destinations": {"GET": "destinations:read", "POST": "destinations:write"},
    "project-key-destination": {"GET": "destinations:read", "PATCH": "destinations:write"},
    "project-key-sources": {"GET": "sources:read", "POST": "sources:write"},
    "project-key-source": {"PATCH": "sources:write"},
    "project-key-source-state": {"GET": "sources:read", "PATCH": "sources:write"},
    "project-key-routes": {"GET": "routes:read", "POST": "routes:write"},
    "project-key-route": {"PATCH": "routes:write", "DELETE": "routes:write"},
    "project-key-bindings": {"GET": "routes:read", "POST": "routes:write"},
    "project-key-binding": {"DELETE": "routes:write"},
    "project-key-alerts": {"GET": "alerts:read", "PUT": "alerts:write"},
    "project-key-detail": {"GET": "usage:read"},
    "project-key-usage": {"GET": "usage:read"},
    "project-key-source-metrics": {"GET": "metrics:read"},

    "project-detail": {"GET": "usage:read"},
    "usage": {"GET": "usage:read"},
    "endpoint-list-create": {"GET": "destinations:read", "POST": "destinations:write"},
    "endpoint-detail": {"GET": "destinations:read", "PATCH": "destinations:write"},
    "destination-delivery-contract": {
        "GET": "destinations:read", "PUT": "transforms:write", "PATCH": "transforms:write",
    },
    "endpoint-rotate-secret": {"POST": "secrets:rotate"},
    "ingress-source-rotate": {"POST": "secrets:rotate"},
    "event-list-create": {"GET": "events:read", "POST": "events:write"},
    "event-fanout": {"POST": "events:write"},
    "event-detail": {"GET": "events:read"},
    "event-replay": {"POST": "events:replay"},
    "delivery-stats": {"GET": "metrics:read"},
    "delivery-window-metrics": {"GET": "metrics:read"},
    "ingress-sources": {"GET": "sources:read", "POST": "sources:write"},
    "ingress-source-detail": {"GET": "sources:read", "PATCH": "sources:write"},
    "ingress-routes": {"GET": "routes:read", "POST": "routes:write"},
    "ingress-route-detail": {
        "GET": "routes:read", "PATCH": "routes:write",
        "DELETE": "routes:write",
    },
    "ingress-bindings": {"GET": "routes:read", "POST": "routes:write"},
    "ingress-binding-detail": {"GET": "routes:read", "DELETE": "routes:write"},
    "ingress-messages": {"GET": "events:read"},
    "ingress-message-detail": {"GET": "events:read"},
    "ingress-message-redispatch": {"POST": "events:replay"},
    "ingress-stats": {"GET": "metrics:read"},
}


def valid_explicit_scopes(scopes):
    return (
        isinstance(scopes, list)
        and bool(scopes)
        and all(
            isinstance(scope, str)
            and (scope in SCOPE_DESCRIPTIONS or scope in STAGED_PROJECT_SCOPES)
            for scope in scopes
        )
        and len(scopes) == len(set(scopes))
    )


def key_allows_scope(scopes, required):
    """Legacy keys retain their grants; malformed explicit grants always deny."""
    return scopes is None or (
        valid_explicit_scopes(scopes) and required in scopes
    )


def require_django_key_scope(scopes, *, route_name, method):
    if scopes is None:
        return  # Preserve existing legacy behavior.
    action = "GET" if method == "HEAD" else method
    required = DJANGO_ROUTE_SCOPES.get(route_name, {}).get(action)
    if required is None or not key_allows_scope(scopes, required):
        raise PermissionDenied({
            "detail": "This API key does not have permission for this operation.",
            "code": "API_KEY_SCOPE_REQUIRED",
        })


ISSUABLE_EVENT_SCOPES = frozenset({"events:read", "events:write"})
ISSUABLE_PROJECT_SCOPES_V2 = ISSUABLE_EVENT_SCOPES | {"events:replay", "metrics:read"}
ISSUABLE_PROJECT_SCOPES_V3 = frozenset(SCOPE_DESCRIPTIONS)
OWNER_ONLY_PROJECT_SCOPES = frozenset({"alerts:read", "alerts:write"})


def issuable_event_scopes(scopes):
    return valid_explicit_scopes(scopes) and set(scopes) <= ISSUABLE_EVENT_SCOPES


def issuable_v2_scopes(scopes):
    return valid_explicit_scopes(scopes) and set(scopes) <= ISSUABLE_PROJECT_SCOPES_V2


def issuable_project_scopes(scopes):
    return valid_explicit_scopes(scopes) and set(scopes) <= ISSUABLE_PROJECT_SCOPES_V3


def scope_catalog(*, scoped_events_available=False, scoped_project_available=False,
                  scoped_resources_available=False, owner=False):
    django_supported = {
        scope for methods in DJANGO_ROUTE_SCOPES.values() for scope in methods.values()
    }
    available = (
        ISSUABLE_PROJECT_SCOPES_V3 if scoped_resources_available
        else ISSUABLE_PROJECT_SCOPES_V2 if scoped_project_available
        else ISSUABLE_EVENT_SCOPES if scoped_events_available else frozenset()
    )
    if not owner:
        available = available - OWNER_ONLY_PROJECT_SCOPES
    return {
        "version": SCOPE_CATALOG_VERSION,
        "scoped_issuance_available": bool(available),
        "full_project_access": {
            "label": "Full project access",
            "description": (
                "Standard project key access within the issuing project, subject to "
                "existing endpoint authorization and plan limits. Does not grant "
                "account, workspace, or operator administration."
            ),
        },
        "scopes": [
            {
                "id": scope,
                "description": description,
                "title": SCOPE_LABELS[scope][0],
                "group": SCOPE_LABELS[scope][1],
                "django_route_mapped": scope in django_supported,
                "available": scope in available,
            }
            for scope, description in SCOPE_DESCRIPTIONS.items()
        ],
    }
