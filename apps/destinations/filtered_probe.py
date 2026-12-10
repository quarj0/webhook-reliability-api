"""Probe a receiver only through the worker's existing filtered egress proxy."""

import base64
import hmac
from urllib.parse import urlsplit

import httpx
from celery import shared_task
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ValidationError

from apps.webhooks.security import validate_public_webhook_url


def validate_probe_url(url):
    try:
        # Keep the same HTTPS-only scope in both transports and validate twice:
        # on admission and immediately before the background worker opens a tunnel.
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.port not in (None, 443) or "\\" in url:
            raise ValueError
        validate_public_webhook_url(url, resolve_dns=False)
        normalized = httpx.URL(url)
        if normalized.scheme != "https" or normalized.port not in (None, 443):
            raise ValueError
        if normalized.userinfo or normalized.fragment or not normalized.host:
            raise ValueError
    except (ValueError, ValidationError, httpx.InvalidURL):
        raise ValidationError("Enter a public HTTPS URL on port 443.") from None
    return url


def _envelope():
    # Do not put a plaintext URL in Celery messages: receiver query strings can
    # be sensitive and older workers can log an unregistered task body.
    key = hmac.digest(
        settings.SECRET_KEY.encode(), b"hookstride:destination-probe:v1", "sha256",
    )
    return Fernet(base64.urlsafe_b64encode(key))


def seal_probe_url(url):
    return _envelope().encrypt(url.encode()).decode("ascii")


@shared_task(
    name="hookstride.probe_destination_url",
    acks_late=False,
    track_started=False,
    time_limit=5,
)
def probe_destination_url(sealed_url):
    proxy = settings.WEBHOOK_EGRESS_PROXY
    if not proxy:
        return {"available": False}
    try:
        if not isinstance(sealed_url, str) or len(sealed_url) > 4096:
            return {"available": False}
        url = _envelope().decrypt(sealed_url.encode("ascii"), ttl=10).decode()
        validate_probe_url(url)
    except (InvalidToken, UnicodeError, ValidationError):
        return {"available": False}

    # The proxy is fixed deployment configuration, never derived from the URL.
    # It resolves the host and blocks local/private addresses at connect time.
    try:
        # Bypass Client's INFO request logger, which includes the full URL.
        # A single transport request never follows redirects or reads a body.
        request = httpx.Request(
            "HEAD",
            url,
            headers={"User-Agent": "Hookstride URL check"},
            extensions={"timeout": httpx.Timeout(3.0).as_dict()},
        )
        with httpx.HTTPTransport(proxy=proxy, trust_env=False) as transport:
            result = transport.handle_request(request)
            try:
                status = result.status_code
            finally:
                result.close()
    except (httpx.InvalidURL, ValueError):
        return {"available": False}
    except httpx.TransportError:
        return {"available": True, "reachable": False, "status": None}
    return {
        "available": True,
        "reachable": 200 <= status < 300 or status in {401, 403, 405},
        "status": status,
    }
