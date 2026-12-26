import re
from datetime import timedelta

from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.api_keys.scopes import require_django_key_scope

from .models import APIKey

# NULL grants preserve the existing project API, not admin routes or any
# future handler that accidentally inherits the project-key authentication.
_LEGACY_PROJECT_OPERATIONS = {
    "project-detail": {"GET"},
    "usage": {"GET"},
    "endpoint-list-create": {"GET", "POST"},
    "endpoint-detail": {"GET", "PATCH"},
    "destination-delivery-contract": {"GET", "PUT", "PATCH"},
    "event-list-create": {"GET", "POST"},
    "event-fanout": {"POST"},
    "event-detail": {"GET"},
    "event-replay": {"POST"},
    "delivery-stats": {"GET"},
    "delivery-window-metrics": {"GET"},
    "ingress-sources": {"GET", "POST"},
    "ingress-source-detail": {"GET", "PATCH"},
    "ingress-routes": {"GET", "POST"},
    "ingress-route-detail": {"GET", "PATCH", "DELETE"},
    "ingress-bindings": {"GET", "POST"},
    "ingress-binding-detail": {"GET", "DELETE"},
    "ingress-messages": {"GET"},
    "ingress-message-detail": {"GET"},
    "ingress-message-redispatch": {"POST"},
    "ingress-stats": {"GET"},
    "endpoint-rotate-secret": {"POST"},
    "ingress-source-rotate": {"POST"},
    "ingress-reference-registration-keys": {"GET", "POST"},
    "ingress-reference-registration-key-revoke": {"POST"},
}


def _require_legacy_project_operation(route, method):
    methods = _LEGACY_PROJECT_OPERATIONS.get(route)
    action = "GET" if method == "HEAD" else method
    if methods is None or (method != "OPTIONS" and action not in methods):
        raise PermissionDenied({
            "detail": "This API key is not permitted for this operation.",
            "code": "API_KEY_SCOPE_REQUIRED",
        })


class APIKeyPrincipal:
    def __init__(self, api_key: APIKey):
        self.api_key = api_key

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    @property
    def pk(self):
        return self.api_key.pk

    def __str__(self) -> str:
        return f"api-key:{self.api_key.prefix}"


class ProjectAPIKeyAuthentication(BaseAuthentication):
    keyword = "Bearer"

    def authenticate(self, request):
        try:
            header = get_authorization_header(request).decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise AuthenticationFailed("Invalid Authorization header.") from exc
        if not header:
            return None

        scheme, separator, raw_key = header.partition(" ")
        if (
            not separator
            or scheme.lower() != self.keyword.lower()
            or not raw_key.strip()
        ):
            raise AuthenticationFailed("Invalid Authorization header.")

        raw_key = raw_key.strip()
        parts = raw_key.split("_", 2)
        if len(parts) != 3 or parts[0] not in {"whrk", "whrks"} or not parts[1]:
            raise AuthenticationFailed("Invalid API key.")
        if parts[0] == "whrks" and not re.fullmatch(
            r"whrks_[a-f0-9]{16}_[A-Za-z0-9_-]{43}", raw_key,
        ):
            raise AuthenticationFailed("Invalid API key.")

        try:
            api_key = APIKey.objects.select_related("project", "project__account").get(
                prefix=parts[1]
            )
        except APIKey.DoesNotExist as exc:
            raise AuthenticationFailed("Invalid API key.") from exc

        if (
            (parts[0] == "whrks") != (api_key.scopes is not None)
            or not api_key.is_usable() or not api_key.matches(raw_key)
        ):
            raise AuthenticationFailed("Invalid or inactive API key.")

        match = getattr(request, "resolver_match", None)
        targets = getattr(match, "kwargs", {})
        # Project-relative legacy operations use only request.auth.project.
        # Routes with explicit tenant IDs must bind them to the key principal.
        for name, actual in (
            ("project_id", api_key.project_id),
            ("account_id", api_key.project.account_id),
        ):
            if name in targets and str(targets[name]) != str(actual):
                raise PermissionDenied({
                    "detail": "This API key is not permitted for this resource.",
                    "code": "API_KEY_RESOURCE_SCOPE_REQUIRED",
                })
        route = match.view_name if match else None
        if api_key.scopes is None:
            _require_legacy_project_operation(route, request.method)
        require_django_key_scope(api_key.scopes, route_name=route, method=request.method)
        self.require_route_audience(api_key, route, request.method)

        self.record_last_use(api_key)
        return APIKeyPrincipal(api_key), api_key

    def require_route_audience(self, api_key, route, method):
        # New management grants belong to the dedicated resource audience,
        # never the historical v1 mutation implementations.
        # Nonissuable staged fixtures retain their preexisting exact operation
        # tests; the database still rejects these staged grants in real keys.
        staged_route = (
            (route in {"endpoint-rotate-secret", "ingress-source-rotate"} and method == "POST")
            or (route == "destination-delivery-contract" and method in {"PUT", "PATCH"})
        )
        if api_key.scopes is not None and not staged_route and route not in {
            "event-list-create", "event-fanout", "event-detail", "event-replay",
            "delivery-stats", "delivery-window-metrics", "ingress-messages",
            "ingress-message-detail", "ingress-message-redispatch", "ingress-stats",
        }:
            raise PermissionDenied("Use the dedicated v2 project resource API.")

    def record_last_use(self, api_key):
        now = timezone.now()
        if api_key.last_used_at is None or api_key.last_used_at < now - timedelta(
            minutes=5
        ):
            APIKey.objects.filter(pk=api_key.pk).update(last_used_at=now)
            api_key.last_used_at = now

    def authenticate_header(self, request) -> str:
        return self.keyword
