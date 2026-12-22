"""Scoped key issuance uses the exact commissioned deployment and project receipts."""

import json
import re
from hashlib import sha256
from urllib.parse import urlsplit

import httpx
from django.conf import settings
from rest_framework.exceptions import PermissionDenied

from apps.api_keys.scopes import issuable_event_scopes, issuable_project_scopes, issuable_v2_scopes

_PROTOCOL = "whrks-v1"
_DOMAIN = b"hookstride:scoped-event-key:v1\x00"
_client = httpx.Client(timeout=3.0, follow_redirects=False, trust_env=False)


def scoped_go_digest(digest):
    """Separate projection digest: old publishers only know the raw SHA256."""
    if not isinstance(digest, bytes) or len(digest) != 32:
        raise ValueError("Invalid project API key digest.")
    return sha256(_DOMAIN + digest).digest()


_DEV_EDGE = "https://api-dev.hookstride.com"
_PROD_EDGE = "https://api.hookstride.com"
_PRODUCTION_DASHBOARD_HOST = re.compile(r"hookstride-prod-managed-go-api-[a-f0-9]{7}")


def _canonical_edge(value):
    try:
        origin = urlsplit(value)
        if (
            origin.scheme != "https" or origin.hostname not in {
                "api-dev.hookstride.com", "api.hookstride.com",
            }
            or origin.port not in (None, 443)
            or origin.username is not None or origin.password is not None
            or origin.query or origin.fragment
            or origin.path not in ("", "/", "/go", "/go/")
        ):
            return None
        return "https://" + origin.hostname
    except (TypeError, ValueError, AttributeError):
        return None


def scoped_public_api_origin():
    """Bind public receipt probes to the configured canonical deployment."""
    origin = _canonical_edge(settings.GO_INBOUND_ORIGIN)
    event_origin = getattr(settings, "GO_EVENT_API_ORIGIN", "")
    # The config publisher may not need the public event URL. If supplied, it
    # must agree with the inbound edge, never select a different deployment.
    if event_origin and _canonical_edge(event_origin) != origin:
        return None
    if origin == _DEV_EDGE and not getattr(settings, "GO_SCOPED_EVENT_KEYS_ENABLED", False):
        return None
    # Production has no separate user-facing feature flag. Its controller
    # pins the canonical public origins and managed private generation, and
    # the runtime capability must still prove the project and schema.
    return origin


def scoped_issuance_configured():
    """Whether this publisher can attest its own canonical deployment."""
    return scoped_public_api_origin() is not None


def _private_receipt_scope_matches(origin):
    try:
        private = urlsplit(settings.GO_DASHBOARD_ORIGIN)
        production_host = bool(
            private.hostname and _PRODUCTION_DASHBOARD_HOST.fullmatch(private.hostname)
        )
        if origin == _PROD_EDGE:
            return (
                _canonical_edge(getattr(settings, "GO_EVENT_API_ORIGIN", "")) == _PROD_EDGE
                and urlsplit(settings.GO_EVENT_API_ORIGIN).path in ("", "/")
                and production_host and private.scheme == "http" and private.port == 8088
                and private.username is None and private.password is None
                and not private.query and not private.fragment and private.path in ("", "/")
            )
        # A production generation must never verify public dev receipts.
        return origin == _DEV_EDGE and not production_host
    except (TypeError, ValueError, AttributeError):
        return False


def public_scoped_event_edge_available(*, project_scopes=False, resource_scopes=False):
    """Check the exact configured public edge independently of the private receipt."""
    origin = scoped_public_api_origin()
    if origin is None or not _private_receipt_scope_matches(origin):
        return False
    try:
        with _client.stream("GET", origin + "/api/v2/health/") as response:
            return (
                response.status_code == 200
                and response.headers.get("X-Hookstride-Data-Plane") == "go"
                and response.headers.get("X-Hookstride-Scoped-Event-Keys") == _PROTOCOL
                and (not project_scopes or response.headers.get(
                    "X-Hookstride-Scoped-Project-Keys"
                ) == "whrks-v2")
                and (not resource_scopes or response.headers.get(
                    "X-Hookstride-Scoped-Resource-Keys"
                ) == "whrks-v3")
            )
    except (httpx.HTTPError, ValueError):
        return False


def _scoped_keys_available(project, *, project_scopes=False, resource_scopes=False):
    origin = scoped_public_api_origin()
    if origin is None or not _private_receipt_scope_matches(origin) or not (
        project and project.is_active and project.account.is_active
        and project.environment == "production" and project.django_admission_epoch
    ):
        return False
    from apps.events.go_history import go_api_url, project_history_token

    try:
        with _client.stream(
            "GET", go_api_url(
                "scoped-resource-key-capability/" if resource_scopes
                else "scoped-project-key-capability/" if project_scopes
                else "scoped-event-key-capability/"
            ),
            headers={
                "Authorization": f"Bearer {project_history_token(project)}",
                "X-Hookstride-Project": str(project.pk),
            },
        ) as response:
            if (response.status_code != 200
                    or response.headers.get("X-Hookstride-Data-Plane") != "go"):
                return False
            body = bytearray()
            for chunk in response.iter_bytes():
                if len(body) + len(chunk) > 1024:
                    return False
                body.extend(chunk)
            private_available = json.loads(body) == {
                "available": True, "project": str(project.pk),
                "protocol": ("whrks-v3" if resource_scopes else "whrks-v2"
                             if project_scopes else _PROTOCOL),
            }
        return private_available and public_scoped_event_edge_available(
            project_scopes=project_scopes, resource_scopes=resource_scopes,
        ) and (not resource_scopes or public_resource_edge_available())
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        return False


def scoped_event_keys_available(project):
    return _scoped_keys_available(project)


def scoped_project_keys_available(project):
    return _scoped_keys_available(project, project_scopes=True)


def public_resource_edge_available():
    origin = scoped_public_api_origin()
    if origin is None or not _private_receipt_scope_matches(origin):
        return False
    try:
        with _client.stream(
            "GET", origin + "/control/v2/project-api/capability/",
        ) as response:
            return (
                response.status_code == 200 and response.headers.get(
                    "X-Hookstride-Scoped-Resource-Keys",
                ) == "whrks-v3"
            )
    except (httpx.HTTPError, ValueError):
        return False


def scoped_resource_keys_available(project):
    return _scoped_keys_available(project, project_scopes=True, resource_scopes=True)


def requested_scopes_available(project, scopes):
    if not issuable_project_scopes(scopes):
        return False
    if issuable_event_scopes(scopes):
        return scoped_event_keys_available(project)
    if issuable_v2_scopes(scopes):
        return scoped_project_keys_available(project)
    return scoped_resource_keys_available(project)


def require_scoped_event_keys(project, scopes):
    if not requested_scopes_available(project, scopes):
        raise PermissionDenied({
            "detail": "Scoped API keys require a commissioned compatible project runtime.",
            "code": "SCOPED_API_KEYS_UNAVAILABLE",
        })
    return sorted(scopes)
