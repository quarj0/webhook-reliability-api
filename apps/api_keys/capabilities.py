"""Scoped event-key issuance is gated by the exact commissioned dev publisher."""

import json
from hashlib import sha256
from urllib.parse import urlsplit

import httpx
from django.conf import settings
from rest_framework.exceptions import PermissionDenied

from apps.api_keys.scopes import issuable_event_scopes

_PROTOCOL = "whrks-v1"
_DOMAIN = b"hookstride:scoped-event-key:v1\x00"
_client = httpx.Client(timeout=3.0, follow_redirects=False, trust_env=False)


def scoped_go_digest(digest):
    """Separate projection digest: old publishers only know the raw SHA256."""
    if not isinstance(digest, bytes) or len(digest) != 32:
        raise ValueError("Invalid project API key digest.")
    return sha256(_DOMAIN + digest).digest()


def scoped_issuance_configured():
    """The activation is never inherited by a production deployment."""
    if not getattr(settings, "GO_SCOPED_EVENT_KEYS_ENABLED", False):
        return False
    try:
        origin = urlsplit(settings.GO_INBOUND_ORIGIN)
        return (
            origin.scheme == "https"
            and origin.hostname == "api-dev.hookstride.com"
            and origin.port in (None, 443)
            and origin.username is None and origin.password is None
            and not origin.query and not origin.fragment
            and origin.path.rstrip("/") in ("", "/go")
        )
    except (TypeError, ValueError, AttributeError):
        return False


def public_scoped_event_edge_available():
    """Check exact public dev edge independently of the private publisher receipt."""
    try:
        with _client.stream("GET", "https://api-dev.hookstride.com/api/v2/health/") as response:
            return (
                response.status_code == 200
                and response.headers.get("X-Hookstride-Data-Plane") == "go"
                and response.headers.get("X-Hookstride-Scoped-Event-Keys") == _PROTOCOL
            )
    except (httpx.HTTPError, ValueError):
        return False


def scoped_event_keys_available(project):
    if not scoped_issuance_configured() or not (
        project and project.is_active and project.account.is_active
        and project.environment == "production" and project.django_admission_epoch
    ):
        return False
    from apps.events.go_history import go_api_url, project_history_token

    try:
        with _client.stream(
            "GET", go_api_url("scoped-event-key-capability/"),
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
                "available": True, "project": str(project.pk), "protocol": _PROTOCOL,
            }
        return private_available and public_scoped_event_edge_available()
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        return False


def require_scoped_event_keys(project, scopes):
    if not issuable_event_scopes(scopes) or not scoped_event_keys_available(project):
        raise PermissionDenied({
            "detail": "Scoped event API keys require a commissioned compatible dev project.",
            "code": "SCOPED_API_KEYS_UNAVAILABLE",
        })
    return sorted(scopes)
