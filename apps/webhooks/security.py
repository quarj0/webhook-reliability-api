"""Always-required public destination validation; the proxy is final DNS authority."""

import ipaddress
import re
import socket
from urllib.parse import urlparse

from django.conf import settings
from django.core.exceptions import ValidationError

# Match the filtering proxy and Go probe's explicit special-use exclusions.
# is_global alone is insufficient (for example multicast and some translations).
BLOCKED_DESTINATION_PREFIXES = tuple(
    ipaddress.ip_network(value)
    for value in (
        "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
        "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
        "192.88.99.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24",
        "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4", "64:ff9b::/96",
        "100::/64", "2001:db8::/32", "fc00::/7", "fe80::/10", "ff00::/8",
    )
)
BLOCKED_DESTINATION_NAMES = ("localhost", "local", "internal", "home.arpa", "test", "invalid")


def public_destination_address(address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        if address.scope_id is not None:
            return False
        address = address.ipv4_mapped or address
    return (
        address.is_global and not address.is_multicast and not address.is_reserved
        and not address.is_loopback and not address.is_link_local and not address.is_unspecified
        and not any(
            address.version == network.version and address in network
            for network in BLOCKED_DESTINATION_PREFIXES
        )
    )


def _ambiguous_address_part(label: str) -> bool:
    # ASCII label syntax is already checked. Avoid regex backtracking on
    # repeated zeros while rejecting every decimal or hexadecimal component.
    return (bool(label) and all("0" <= ch <= "9" for ch in label)) or (
        label.startswith("0x") and len(label) > 2
        and all(ch in "0123456789abcdef" for ch in label[2:])
    )


def public_destination_host(raw: str) -> bool:
    """Pure syntax/literal policy, also safe to use for historical diagnostic URLs."""
    host = str(raw).lower()
    if not host or "%" in host or any(ch.isspace() or ord(ch) < 32 for ch in host):
        return False
    if host.endswith("."):
        host = host[:-1]
    try:
        return public_destination_address(ipaddress.ip_address(host))
    except ValueError:
        pass
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return False
    labels = host.split(".")
    if (len(host) > 253 or len(labels) < 2 or ":" in host
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                   for label in labels)):
        return False
    if all(_ambiguous_address_part(label) for label in labels):
        return False
    return not any(
        host == suffix or host.endswith("." + suffix) for suffix in BLOCKED_DESTINATION_NAMES
    )


def validate_public_webhook_url(value: str, *, resolve_dns: bool = True) -> str:
    """Reject unsafe syntax/literals and every non-public resolved address.

    The configured filtering proxy independently resolves and filters the
    actual connection, so a stale registration DNS answer never grants bypass.
    """
    if (not isinstance(value, str) or "\\" in value
            or any(ch.isspace() or ord(ch) < 32 for ch in value)):
        raise ValidationError("Webhook URL is invalid.")
    try:
        parsed = urlparse(value)
        host = parsed.hostname
    except (ValueError, TypeError) as exc:
        raise ValidationError("Webhook URL is invalid.") from exc
    try:
        explicit_port = parsed.port
    except ValueError as exc:
        raise ValidationError("Webhook URL has an invalid port.") from exc
    if parsed.scheme not in {"http", "https"}:
        raise ValidationError("Webhook URL must use http or https.")
    if not host:
        raise ValidationError("Webhook URL must include a hostname.")
    if parsed.username is not None or parsed.password is not None:
        raise ValidationError("Webhook URL must not include credentials.")
    if "#" in value:
        raise ValidationError("Webhook URL must not include a fragment.")
    if explicit_port is not None and explicit_port < 1:
        raise ValidationError("Webhook URL has an invalid port.")
    port = explicit_port if explicit_port is not None else (443 if parsed.scheme == "https" else 80)

    # Preserve the existing environment-specific, public legacy-port policy.
    if (
        settings.WEBHOOK_EGRESS_PROXY
        and not settings.WEBHOOK_EGRESS_LEGACY_DESTINATIONS
        and (parsed.scheme != "https" or port != 443)
    ):
        raise ValidationError("This environment requires HTTPS destinations on port 443.")
    if not public_destination_host(host):
        raise ValidationError("Webhook URL must resolve only to public IP addresses.")
    if not resolve_dns:
        return value
    try:
        addresses = socket.getaddrinfo(host, port)
    except (socket.gaierror, UnicodeError, ValueError) as exc:
        raise ValidationError("Webhook hostname could not be resolved.") from exc
    if not addresses:
        raise ValidationError("Webhook hostname could not be resolved.")
    try:
        if not all(public_destination_address(ipaddress.ip_address(item[4][0]))
                   for item in addresses):
            raise ValidationError("Webhook URL must resolve only to public IP addresses.")
    except (IndexError, TypeError, ValueError) as exc:
        raise ValidationError("Webhook hostname could not be resolved.") from exc
    return value
