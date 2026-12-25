"""Authenticate a dedicated portal edge, never a caller-supplied Host header."""

import hashlib
import hmac
import json
import re
import time
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponseNotFound
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from .domain_lifecycle import domain_ready, managed_hostname
from .domain_models import PortalDomain, PortalDomainSession
from .domain_provider import public_subdomain

HEADER_HOST = "X-Hookstride-Portal-Host"
HEADER_TIME = "X-Hookstride-Portal-Time"
HEADER_SIGNATURE = "X-Hookstride-Portal-Signature"
HEADERS = (HEADER_HOST, HEADER_TIME, HEADER_SIGNATURE)
WINDOW_SECONDS = 30
BODY_LIMIT = 32768
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_PATHS = (
    re.compile(r"/control/v2/portal/(session|destination|subscriptions|test|events)/\Z"),
    re.compile(rf"/control/v2/portal/events/{_UUID}(/replay)?/\Z"),
    re.compile(rf"/control/v2/portal/logo/{_UUID}/\Z"),
)
_ERROR = "Invalid or expired portal grant."


class PortalEdgeBoundary:
    """An attested custom-host request is never a management or dashboard request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if any(header in request.headers for header in HEADERS) and not any(
            expression.fullmatch(request.path) for expression in _PATHS
        ):
            return HttpResponseNotFound()
        return self.get_response(request)


def edge_key():
    value = getattr(settings, "HOOKSTRIDE_PORTAL_EDGE_HMAC_KEY", "")
    return bytes.fromhex(value) if re.fullmatch(r"[0-9a-fA-F]{64}", value) else None


def signature(key, hostname, method, target, timestamp, bearer, body):
    payload = json.dumps(
        [
            "portal-edge-v1",
            hostname,
            method,
            target,
            timestamp,
            hashlib.sha256(bearer.encode("ascii")).hexdigest(),
            hashlib.sha256(body).hexdigest(),
        ],
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("ascii")
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def edge_context(request):
    """Run before DRF parsers; bind signature to exact original bearer and body."""
    if not any(header in request.headers for header in HEADERS):
        return None
    try:
        hostname = request.headers[HEADER_HOST]
        timestamp = request.headers[HEADER_TIME]
        signed = request.headers[HEADER_SIGNATURE]
        key = edge_key()
        if (
            not key
            or hostname != public_subdomain(hostname)
            or not re.fullmatch(r"[0-9]{1,12}", timestamp)
            or abs(int(timestamp) - int(time.time())) > WINDOW_SECONDS
            or not re.fullmatch(r"[0-9a-f]{64}", signed)
            or not any(expression.fullmatch(request.path) for expression in _PATHS)
            or not request.is_secure()
        ):
            raise ValueError
        body = request._request.body
        if len(body) > BODY_LIMIT:
            raise ValueError
        expected = signature(
            key,
            hostname,
            request.method,
            request.get_full_path(),
            timestamp,
            request.headers.get("Authorization", ""),
            body,
        )
        if not hmac.compare_digest(expected, signed):
            raise ValueError
        if request.headers.get("Origin") != "https://" + hostname:
            raise ValueError
        return hostname
    except KeyError, ValueError, UnicodeError, OSError:
        raise AuthenticationFailed(_ERROR) from None


def domain_for_session(project, origin):
    hostname = urlsplit(origin).hostname
    # A previously provisioned hostname never becomes a generic configured
    # origin merely because it was removed or a new merchant claims it.
    if managed_hostname(hostname):
        row = PortalDomain.objects.filter(
            workspace_id=project.account_id,
            hostname=hostname,
        ).first()
        if row is None or not domain_ready(row):
            raise PermissionDenied("The customer portal domain is not active for this workspace.")
        return row
    return None


def bind_domain_session(session, domain):
    if domain:
        PortalDomainSession.objects.create(
            session=session,
            domain=domain,
            generation=domain.generation,
        )


def check_session_domain(request, project, session):
    attested = getattr(request, "portal_edge_hostname", None)
    link = PortalDomainSession.objects.filter(session=session).select_related("domain").first()
    if link is None:
        if attested or managed_hostname(urlsplit(session.origin).hostname):
            raise AuthenticationFailed(_ERROR)
        return False
    row = link.domain
    if (
        attested != row.hostname
        or row.workspace_id != project.account_id
        or link.generation != row.generation
        or session.origin != "https://" + row.hostname
        or not domain_ready(row)
    ):
        raise AuthenticationFailed(_ERROR)
    return True
