"""Bounded DNS and Cloudflare for SaaS adapter.

Only the operator reconciliation command can obtain provider write credentials.
Merchant APIs never call the provider or fetch customer-supplied HTTP URLs.
"""

import ipaddress
import json
import re
from dataclasses import dataclass

import dns.exception
import dns.resolver
import httpx
import tldextract

_CLOUD_API = "https://api.cloudflare.com/client/v4/zones"
_ZONE_ID = re.compile(r"[0-9a-f]{32}\Z")
_HOSTNAME_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
_EXTRACT = tldextract.TLDExtract(
    cache_dir=None, suffix_list_urls=(), include_psl_private_domains=True
)
_RESERVED = ("hookstride.com", "workers.dev", "pages.dev", "localhost", "local", "internal", "test")


class ProviderError(Exception):
    """Never expose upstream response data or credentials to the merchant."""


def public_subdomain(value, *, customer=True):
    if not isinstance(value, str) or len(value) > 253 or value != value.strip():
        raise ValueError("Use a customer-owned public subdomain.")
    hostname = value.lower()
    labels = hostname.split(".")
    if len(labels) < 3 or any(not _LABEL.fullmatch(label) for label in labels):
        raise ValueError("Use a customer-owned public subdomain.")
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        raise ValueError("Use a customer-owned public subdomain.")
    parts = _EXTRACT(hostname)
    if not (parts.suffix and parts.domain and parts.subdomain):
        raise ValueError("Use a customer-owned public subdomain, not an apex.")
    if customer and any(hostname == v or hostname.endswith("." + v) for v in _RESERVED):
        raise ValueError("This hostname is reserved.")
    return hostname


def dns_verified(hostname, challenge, target):
    """Exact direct CNAME and exactly one matching TXT challenge, no HTTP probe."""
    resolver = dns.resolver.Resolver()
    resolver.timeout = 2
    resolver.lifetime = 3
    try:
        cname = resolver.resolve(hostname + ".", "CNAME", search=False)
        txt = resolver.resolve("_hookstride-portal." + hostname + ".", "TXT", search=False)
        return (
            len(cname) == 1
            and str(cname.rrset.name).rstrip(".").lower() == hostname
            and str(cname[0].target).rstrip(".").lower() == target
            and str(txt.rrset.name).rstrip(".").lower() == "_hookstride-portal." + hostname
            and [b"".join(item.strings) for item in txt] == [challenge.encode("ascii")]
        )
    except dns.resolver.NXDOMAIN, dns.resolver.NoAnswer:
        return False
    except dns.exception.DNSException, UnicodeError, AttributeError, ValueError:
        return None


@dataclass(frozen=True)
class Hostname:
    id: str
    hostname: str
    status: str
    ssl_status: str

    @property
    def ready(self):
        return self.status == self.ssl_status == "active"


class CloudflareProvider:
    def __init__(self, zone_id, token, *, transport=None):
        if not _ZONE_ID.fullmatch(zone_id) or not token:
            raise ValueError("Portal SaaS provider is not commissioned.")
        self.zone_id = zone_id
        self.client = httpx.Client(
            headers={"Authorization": "Bearer " + token},
            timeout=10,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )
        self.base = f"{_CLOUD_API}/{zone_id}/custom_hostnames"

    def close(self):
        self.client.close()

    def _request(self, method, path="", *, absent=False, **kwargs):
        try:
            with self.client.stream(method, self.base + path, **kwargs) as response:
                if absent and response.status_code == 404:
                    return None
                response.raise_for_status()
                content = bytearray()
                for chunk in response.iter_bytes(chunk_size=16384):
                    if len(content) + len(chunk) > 131072:
                        raise ValueError
                    content.extend(chunk)
                data = json.loads(content)
            if not isinstance(data, dict) or data.get("success") is not True:
                raise ValueError
            return data
        except httpx.HTTPError, ValueError, KeyError, TypeError:
            raise ProviderError("Portal hostname provider request not confirmed.") from None

    def _hostname(self, row, *, expected=None):
        try:
            if (
                not _HOSTNAME_ID.fullmatch(row["id"])
                or (expected is not None and row["hostname"] != expected)
                or not isinstance(row["hostname"], str)
            ):
                raise ValueError
            status = row.get("status", "unknown")
            ssl = row.get("ssl") or {}
            if row.get("custom_origin_server") or row.get("custom_origin_sni"):
                status = "unexpected_origin"
            return Hostname(
                row["id"], row["hostname"], str(status), str(ssl.get("status", "unknown"))
            )
        except ValueError, TypeError, KeyError, AttributeError:
            raise ProviderError("Portal hostname provider returned an invalid identity.") from None

    def find(self, hostname):
        data = self._request("GET", params={"hostname.exact": hostname, "page": 1, "per_page": 10})
        rows = data.get("result")
        info = data.get("result_info")
        total = info.get("total_count") if isinstance(info, dict) else None
        if (
            not isinstance(rows, list)
            or type(total) is not int
            or total != len(rows)
            or len(rows) > 1
        ):
            raise ProviderError("Portal hostname lookup is ambiguous.")
        return self._hostname(rows[0], expected=hostname) if rows else None

    def quota_used(self):
        data = self._request("GET", "/quota")
        try:
            used = data["result"]["used"]
            if type(used) is not int or not 0 <= used <= 50000:
                raise ValueError
            return used
        except ValueError, KeyError, TypeError:
            raise ProviderError("Portal hostname usage is not confirmed.") from None

    def create(self, hostname):
        data = self._request(
            "POST",
            json={"hostname": hostname, "ssl": {"method": "http", "type": "dv"}},
        )
        return self._hostname(data.get("result"), expected=hostname)

    def get(self, provider_id, hostname):
        if not _HOSTNAME_ID.fullmatch(provider_id):
            raise ProviderError("Invalid provider identity.")
        data = self._request("GET", "/" + provider_id, absent=True)
        if data is None:
            return None
        row = self._hostname(data.get("result"), expected=hostname)
        if row.id != provider_id:
            raise ProviderError("Provider identity does not match.")
        return row

    def delete(self, provider_id):
        if not _HOSTNAME_ID.fullmatch(provider_id):
            raise ProviderError("Invalid provider identity.")
        self._request("DELETE", "/" + provider_id, absent=True)
