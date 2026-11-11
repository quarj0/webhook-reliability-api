"""Resolve client IP only through an explicitly trusted, appending proxy chain."""

from ipaddress import ip_address, ip_network

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


class TrustedClientIPMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        try:
            self.networks = tuple(ip_network(value) for value in settings.TRUSTED_PROXY_CIDRS)
        except ValueError as exc:
            raise ImproperlyConfigured(
                "TRUSTED_PROXY_CIDRS must contain valid IP networks."
            ) from exc

    def trusted(self, address):
        return any(address in network for network in self.networks)

    def __call__(self, request):
        peer = request.META.get("REMOTE_ADDR", "")
        try:
            address = ip_address(peer)
            chain = request.META.get("HTTP_X_FORWARDED_FOR", "")
            if self.trusted(address) and chain and len(chain) <= 1024:
                parts = chain.split(",")
                if len(parts) > 16 or any("%" in part for part in parts):
                    raise ValueError
                forwarded = [ip_address(part.strip()) for part in parts]
                for candidate in reversed(forwarded):
                    if not self.trusted(address):
                        break
                    address = candidate
                request.META["HOOKSTRIDE_PROXY_PEER_ADDR"] = peer
                request.META["REMOTE_ADDR"] = str(address)
        except ValueError:
            # Malformed/untrusted input never selects an attacker-provided IP.
            pass
        return self.get_response(request)
