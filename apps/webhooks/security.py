import ipaddress
import socket
from urllib.parse import urlparse

from django.core.exceptions import ValidationError


def validate_public_webhook_url(value: str) -> str:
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
    try:
        addresses = socket.getaddrinfo(parsed.hostname, port)
    except socket.gaierror as exc:
        raise ValidationError("Webhook hostname could not be resolved.") from exc

    if not addresses:
        raise ValidationError("Webhook hostname could not be resolved.")

    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if not ip.is_global:
            raise ValidationError("Webhook URL must resolve only to public IP addresses.")

    return value
