"""Unwired, fail-closed Cloudflare portal provider contracts.

No view, settings, scheduler or provider provisioning is introduced here.
A future commissioned worker may use these helpers with authenticated,
independently observed provider data. No customer credentials are accepted.
"""

import asyncio
import base64
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from time import monotonic
from urllib.parse import quote, urlencode, urlsplit
from uuid import UUID

import dns.exception
import dns.name
import dns.rcode
import dns.rdataclass
import dns.rdatatype
import dns.resolver
import httpx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from django.utils import timezone

from apps.security.saml_domains import PSL, normalized_domain

CF_API = "https://api.cloudflare.com/client/v4"
TEMPLATE_PATH = "/v2/domainTemplates/providers/hookstride.com/services/portal-ownership"
MAX_PROVIDER_BODY = 65536
PROVIDER_DEADLINE_SECONDS = 5
EVIDENCE_TTL = timedelta(minutes=2)
_HEX = frozenset("0123456789abcdef")
_NONCE = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")


class ProviderContractError(ValueError):
    """Only a safe generic error; never echo provider bodies or submitted URL values."""


def _domain(value):
    try:
        if not isinstance(value, str) or normalized_domain(value) != value:
            raise ValueError
        return value
    except ValueError:
        raise ProviderContractError("Invalid provider hostname.") from None


def _zone_id(value):
    if not isinstance(value, str) or len(value) != 32 or not set(value) <= _HEX:
        raise ProviderContractError("Invalid provider zone.")
    return value


def _uuid(value):
    try:
        result = UUID(str(value))
        if str(result) != str(value) or result.int == 0:
            raise ValueError
        return result
    except ValueError, TypeError, AttributeError:
        raise ProviderContractError("Invalid provider identity.") from None


def _under(host, zone):
    return host.endswith("." + zone)


@dataclass(frozen=True)
class SaaSContract:
    """Future operator-provided *commissioned* SaaS zone, not a feature flag.

    The configuration authority and real checks are separate prerequisites;
    this data class is deliberately not loaded from environment or requests.
    """

    zone_id: str
    zone: str
    cname_target: str
    revision: UUID

    def __post_init__(self):
        _zone_id(self.zone_id)
        _domain(self.zone)
        if not _under(_domain(self.cname_target), self.zone):
            raise ProviderContractError("SaaS target is outside the approved zone.")
        # Never permit the main production site or its subdomains as the
        # fallback SaaS zone. A separately owned/dedicated zone is required.
        if self.zone == "hookstride.com" or _under(self.zone, "hookstride.com"):
            raise ProviderContractError("Use a separate portal-only SaaS zone.")
        _uuid(self.revision)

    def customer_hostname(self, value):
        host = _domain(value)
        if (
            not PSL(host).subdomain
            or host == self.zone
            or _under(host, self.zone)
            or host == "hookstride.com"
            or _under(host, "hookstride.com")
        ):
            raise ProviderContractError("Use a distinct customer subdomain.")
        return host


def custom_hostname_create_body(contract, hostname):
    """A proposal only. No POST or provider mutation is sent by this module."""
    return {
        "hostname": contract.customer_hostname(hostname),
        "ssl": {
            "method": "txt",
            "type": "dv",
            "wildcard": False,
            "settings": {"min_tls_version": "1.2"},
        },
    }


def custom_hostname_url(contract, provider_id=None):
    base = CF_API + "/zones/" + _zone_id(contract.zone_id) + "/custom_hostnames"
    return base if provider_id is None else base + "/" + str(_uuid(provider_id))


@dataclass(frozen=True)
class DNSRecord:
    type: str
    name: str
    value: str
    ttl: int | None = None


@dataclass(frozen=True)
class CustomHostnameSnapshot:
    hostname: str
    provider_id: UUID
    zone_id: str
    provider_revision: UUID
    observed_at: datetime
    hostname_status: str
    certificate_status: str
    records: tuple[DNSRecord, ...]

    @property
    def provider_active(self):
        return self.hostname_status == "active" and self.certificate_status == "active"


def _txt_record(name, value, expected):
    # Exact provider-owned challenge name for this one customer's hostname.
    if (
        not isinstance(name, str)
        or name.lower().removesuffix(".") != expected
        or not isinstance(value, str)
        or not 1 <= len(value) <= 255
        or any(not 33 <= ord(char) <= 126 for char in value)
    ):
        raise ProviderContractError("Unexpected provider DNS challenge.")
    return DNSRecord("TXT", expected, value)


def _status(value):
    # Preserve only a constrained machine state; unknown state can never be active.
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 40
        or any(char not in "abcdefghijklmnopqrstuvwxyz_" for char in value)
    ):
        raise ProviderContractError("Invalid provider status.")
    return value


def parse_custom_hostname(contract, data, *, hostname, provider_id, observed_at):
    host = contract.customer_hostname(hostname)
    expected_id = _uuid(provider_id)
    if not isinstance(data, dict) or data.get("success") is not True or data.get("errors"):
        raise ProviderContractError("Provider response unavailable.")
    result = data.get("result")
    if (
        not isinstance(result, dict)
        or result.get("hostname") != host
        or _uuid(result.get("id")) != expected_id
        or result.get("custom_origin_server") not in (None, "")
        or result.get("custom_origin_sni") not in (None, "")
    ):
        raise ProviderContractError("Provider response does not match this host.")
    ssl = result.get("ssl")
    if (
        not isinstance(ssl, dict)
        or ssl.get("type") != "dv"
        or ssl.get("wildcard") is not False
        or ssl.get("method") not in ("txt", "http")
    ):
        raise ProviderContractError("Unsupported certificate contract.")
    # Never accept contradictory wildcard/foreign certificate host evidence.
    # A pending provider can omit the issued-certificate host list.
    cert_hosts = ssl.get("hosts")
    if ssl.get("status") == "active" and cert_hosts != [host]:
        raise ProviderContractError("Certificate hostname evidence unavailable.")
    if cert_hosts is not None and cert_hosts != [host]:
        raise ProviderContractError("Unexpected certificate hostname evidence.")
    records = []
    ownership = result.get("ownership_verification")
    if ownership is not None:
        if not isinstance(ownership, dict) or ownership.get("type") != "txt":
            raise ProviderContractError("Unsupported ownership proof.")
        records.append(
            _txt_record(
                ownership.get("name"),
                ownership.get("value"),
                "_cf-custom-hostname." + host,
            )
        )
    validation = ssl.get("validation_records", [])
    if not isinstance(validation, list) or len(validation) > 8:
        raise ProviderContractError("Unsupported certificate proof.")
    for entry in validation:
        if not isinstance(entry, dict):
            raise ProviderContractError("Unsupported certificate proof.")
        # API examples use txt_value; common API guide calls it txt_record.
        # Accept either exact field, but never conflicting values.
        value = entry.get("txt_value", entry.get("txt_record"))
        if (
            "txt_value" in entry
            and "txt_record" in entry
            and entry["txt_value"] != entry["txt_record"]
        ):
            raise ProviderContractError("Conflicting certificate proof.")
        if value is not None:
            records.append(_txt_record(entry.get("txt_name"), value, "_acme-challenge." + host))
        elif ssl["method"] == "txt" and ssl.get("status") != "active":
            raise ProviderContractError("Certificate proof is unavailable.")
    records.append(DNSRecord("CNAME", host, contract.cname_target))
    return CustomHostnameSnapshot(
        host,
        expected_id,
        contract.zone_id,
        contract.revision,
        observed_at,
        _status(result.get("status")),
        _status(ssl.get("status")),
        tuple(dict.fromkeys(records)),
    )


def _json_object(items):
    value = {}
    for key, field in items:
        if key in value:
            raise ProviderContractError("Ambiguous provider response.")
        value[key] = field
    return value


def _reject_json_constant(_value):
    raise ProviderContractError("Invalid provider response.")


async def read_custom_hostname(client, contract, *, hostname, provider_id):
    """Bounded async read from the fixed Cloudflare API only.

    A future operator-owned AsyncClient must supply approved TLS egress,
    restricted credentials and nonblocking transport. The full request,
    headers and streamed body share one cancellation deadline; HTTPX's
    per-operation timeout alone cannot bound a drip-fed response.
    """
    deadline = monotonic() + PROVIDER_DEADLINE_SECONDS
    try:
        async with asyncio.timeout(PROVIDER_DEADLINE_SECONDS):
            async with client.stream(
                "GET",
                custom_hostname_url(contract, provider_id),
                follow_redirects=False,
                timeout=3,
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            ) as response:
                if (
                    response.status_code != 200
                    or response.headers.get("Content-Encoding", "identity") != "identity"
                ):
                    raise ProviderContractError("Provider response unavailable.")
                size = 0
                parts = []
                async for chunk in response.aiter_raw():
                    size += len(chunk)
                    if size > MAX_PROVIDER_BODY or monotonic() > deadline:
                        raise ProviderContractError("Provider response exceeds its budget.")
                    parts.append(chunk)
            data = json.loads(
                b"".join(parts),
                object_pairs_hook=_json_object,
                parse_constant=_reject_json_constant,
            )
            snapshot = parse_custom_hostname(
                contract,
                data,
                hostname=hostname,
                provider_id=provider_id,
                observed_at=timezone.now(),
            )
            # The bounded JSON and validation steps are synchronous; reject
            # even if a non-cooperative transport blocked the event loop.
            if monotonic() > deadline:
                raise ProviderContractError("Provider response exceeds its budget.")
            return snapshot
    except (TimeoutError, httpx.HTTPError, httpx.StreamError, ValueError, RecursionError) as exc:
        if isinstance(exc, ProviderContractError):
            raise
        raise ProviderContractError("Provider response unavailable.") from None


def exact_cname_observed(contract, hostname, *, resolver=None):
    """Direct configured-resolver DNS observation; no HTTP or resolved-IP probe.

    CNAME flattening and proxy concealment are intentionally not inferred from
    matching IPs. The future independent verifier needs another reviewed proof
    for those cases; tests supply a synthetic resolver, never live DNS.
    """
    host = contract.customer_hostname(hostname)
    qname = dns.name.from_text(host + ".")
    target = dns.name.from_text(contract.cname_target + ".")
    try:
        resolver = resolver if resolver is not None else dns.resolver.Resolver()
        answer = resolver.resolve(
            qname,
            "CNAME",
            search=False,
            lifetime=3,
            raise_on_no_answer=False,
        )
        # Dnspython follows CNAME chaining before resolving an rrset; even a
        # valid direct CNAME query can produce Answer.rrset=None. Inspect the
        # bounded real DNS response, never infer a target from a terminal IP.
        response = answer.response
        if response.rcode() != dns.rcode.NOERROR or len(response.question) != 1:
            return False
        question = response.question[0]
        if (
            question.name != qname
            or question.rdtype != dns.rdatatype.CNAME
            or question.rdclass != dns.rdataclass.IN
        ):
            return False
        records = [row for row in response.answer if row.rdtype == dns.rdatatype.CNAME]
        if len(records) != 1:
            return False
        rrset = records[0]
        return (
            rrset.name == qname
            and rrset.rdclass == dns.rdataclass.IN
            and len(rrset) == 1
            and next(iter(rrset)).target == target
        )
    except dns.exception.DNSException, OSError, AttributeError, StopIteration, TypeError:
        return False


@dataclass(frozen=True)
class HostObservation:
    """Future restricted verifier receipt; no user/request payload is trusted."""

    hostname: str
    cname_target: str
    tls_hostname: str
    tls_verified: bool
    portal_route_verified: bool
    route_workspace: str
    route_revision: UUID
    observed_at: datetime


def hosted_evidence_current(
    *,
    contract,
    snapshot,
    observation,
    hostname,
    provider_id,
    workspace,
    revision,
    now,
):
    """All four independent dimensions must match this bound generation.

    Authenticated workspaces additionally recheck exact ownership/plan; a
    callback or a provider 'active' state alone cannot confirm readiness.
    """
    try:
        host = contract.customer_hostname(hostname)
        valid_age = (
            timedelta(0) <= now - observation.observed_at <= EVIDENCE_TTL
            and timedelta(0) <= now - snapshot.observed_at <= EVIDENCE_TTL
        )
        return bool(
            valid_age
            and snapshot.provider_active
            and snapshot.hostname == host
            and snapshot.provider_id == _uuid(provider_id)
            and snapshot.zone_id == contract.zone_id
            and snapshot.provider_revision == contract.revision
            and observation.tls_verified is True
            and observation.portal_route_verified is True
            and observation.hostname == host
            and observation.cname_target == contract.cname_target
            and observation.tls_hostname == host
            and observation.route_workspace == str(workspace)
            and observation.route_revision == _uuid(revision)
        )
    except ProviderContractError, AttributeError, TypeError, OverflowError:
        return False


def _approved_base(value, *, cloudflare):
    if not isinstance(value, str) or len(value) > 300:
        raise ProviderContractError("Invalid approved origin.")
    try:
        parts = urlsplit(value)
        host = _domain(parts.hostname)
        if (
            parts.scheme != "https"
            or parts.netloc != host
            or parts.query
            or parts.fragment
            or parts.geturl() != value
            or parts.path.endswith("/")
            or not set(parts.path)
            <= frozenset(
                "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-/",
            )
            or (
                parts.path
                and any(segment in ("", ".", "..") for segment in parts.path[1:].split("/"))
            )
            or (cloudflare and not (host == "cloudflare.com" or _under(host, "cloudflare.com")))
        ):
            raise ValueError
        return value
    except ValueError, TypeError:
        raise ProviderContractError("Invalid approved origin.") from None


@dataclass(frozen=True)
class DomainConnectContract:
    """Values must come from actual Cloudflare onboarding, never from DNS."""

    discovery_base: str
    api_base: str
    apply_base: str
    provider_id: str
    dashboard_origin: str
    key_label: str
    revision: UUID
    template_version: int

    def __post_init__(self):
        for base in (self.discovery_base, self.api_base, self.apply_base):
            _approved_base(base, cloudflare=True)
        _approved_base(self.dashboard_origin, cloudflare=False)
        if urlsplit(self.dashboard_origin).path:
            raise ProviderContractError("Invalid dashboard callback origin.")
        # Exact provider ID comes from onboarding. Do not guess a provider ID
        # or accept it from DNS/settings responses.
        if (
            not isinstance(self.provider_id, str)
            or not 1 <= len(self.provider_id) <= 80
            or not set(self.provider_id) <= frozenset("abcdefghijklmnopqrstuvwxyz0123456789.-")
        ):
            raise ProviderContractError("Unexpected DNS provider.")
        if (
            not isinstance(self.key_label, str)
            or not 1 <= len(self.key_label) <= 63
            or not set(self.key_label) <= frozenset("abcdefghijklmnopqrstuvwxyz0123456789_-")
            or not self.key_label.startswith("_")
        ):
            raise ProviderContractError("Invalid approved key label.")
        _uuid(self.revision)
        if type(self.template_version) is not int or self.template_version != 1:
            raise ProviderContractError("Unexpected template version.")


def relative_customer_host(hostname, zone):
    host, zone = _domain(hostname), _domain(zone)
    if not _under(host, zone) or host == "hookstride.com" or _under(host, "hookstride.com"):
        raise ProviderContractError(
            "Exact delegated zone does not contain the saved customer subdomain."
        )
    return host[: -(len(zone) + 1)]


def discovery_urls(contract, *, hostname, zone, discovery_txt):
    relative_customer_host(hostname, zone)
    # The DNS TXT string is data, never a request destination.
    if discovery_txt != contract.discovery_base.removeprefix("https://"):
        raise ProviderContractError("DNS provider is not commissioned.")
    return (
        contract.discovery_base + "/v2/" + quote(zone, safe="") + "/settings",
        contract.api_base + TEMPLATE_PATH,
    )


def verify_discovery(contract, *, hostname, zone, discovery_txt, settings, template_version):
    discovery_urls(contract, hostname=hostname, zone=zone, discovery_txt=discovery_txt)
    if (
        not isinstance(settings, dict)
        or settings.get("providerId") != contract.provider_id
        or settings.get("urlAPI") != contract.api_base
        or settings.get("urlSyncUX") != contract.apply_base
        or type(template_version) is not int
        or template_version != contract.template_version
    ):
        raise ProviderContractError("DNS provider template is not commissioned.")


def _nonce(value):
    if not isinstance(value, str) or len(value) != 43 or not set(value) <= _NONCE:
        raise ProviderContractError("Invalid callback nonce.")
    return value


def rsa_sign_query(private_key, data):
    """Domain Connect RS256 signature; never generate/load private keys here."""
    if not isinstance(private_key, rsa.RSAPrivateKey) or private_key.key_size < 2048:
        raise ProviderContractError("Invalid approved signing key.")
    return private_key.sign(data, padding.PKCS1v15(), hashes.SHA256())


def signed_ownership_apply_url(
    contract,
    *,
    hostname,
    zone,
    challenge,
    nonce,
    signer,
):
    # Caller must have matched approved discovery & exact current durable
    # callback reservation before offering this request to the user.
    relative = relative_customer_host(hostname, zone)
    callback = (
        contract.dashboard_origin + "/portal-domain-return?" + urlencode({"nonce": _nonce(nonce)})
    )
    query = urlencode(
        [
            ("domain", zone),
            ("host", relative),
            ("challenge", str(_uuid(challenge))),
            ("redirect_uri", callback),
        ],
        quote_via=quote,
    )
    signature = signer(query.encode("ascii"))
    if not isinstance(signature, bytes) or not 256 <= len(signature) <= 1024:
        raise ProviderContractError("Invalid provider signature.")
    # Cloudflare ignores state, so nonce is part of signed redirect URI.
    # Domain Connect excludes key and sig from signed bytes; sig is last.
    suffix = urlencode(
        [
            ("key", contract.key_label),
            ("sig", base64.b64encode(signature).decode("ascii")),
        ],
        quote_via=quote,
    )
    return contract.apply_base + TEMPLATE_PATH + "/apply?" + query + "&" + suffix
