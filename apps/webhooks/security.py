import ipaddress
import socket
from urllib.parse import urlparse

from django.conf import settings
from django.core.exceptions import ValidationError


def validate_public_webhook_url(value: str, *, resolve_dns: bool = True) -> str:
    """Reject unsafe URL syntax and IP literals.

    API creation always resolves public DNS names. With a hardened outbound
    proxy, Celery lets Squid resolve domains at connection time to avoid
    trusting a separate, stale worker DNS answer.
    """
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"}:
        raise ValidationError("Webhook URL must use http or https.")
    if not parsed.hostname:
        raise ValidationError("Webhook URL must include a hostname.")
    if parsed.username or parsed.password:
        raise ValidationError("Webhook URL must not include credentials.")
    if parsed.fragment:
        raise ValidationError("Webhook URL must not include a fragment.")

    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise ValidationError("Webhook URL has an invalid port.") from exc
    # Development ingress stays HTTPS/443-only. Production can explicitly
    # preserve existing public HTTP and custom-port receivers through its
    # filtered proxy, without allowing private/metadata destinations.
    if (
        settings.WEBHOOK_EGRESS_PROXY
        and not settings.WEBHOOK_EGRESS_LEGACY_DESTINATIONS
        and (parsed.scheme != "https" or port != 443)
    ):
        raise ValidationError(
            "This environment requires HTTPS destinations on port 443."
        )

    # IP literal checks never depend on a DNS lookup, even when a trusted
    # proxy performs the final destination resolution.
    try:
        literal = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        literal = None
    if literal is not None and not literal.is_global:
        raise ValidationError("Webhook URL must resolve only to public IP addresses.")

    if not resolve_dns:
        return value

    try:
        addresses = socket.getaddrinfo(parsed.hostname, port)
    except socket.gaierror as exc:
        raise ValidationError("Webhook hostname could not be resolved.") from exc

    if not addresses:
        raise ValidationError("Webhook hostname could not be resolved.")

    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if not ip.is_global:
            raise ValidationError(
                "Webhook URL must resolve only to public IP addresses."
            )

    return value
