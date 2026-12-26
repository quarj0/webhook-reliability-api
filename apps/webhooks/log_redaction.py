"""Redacted, bounded diagnostics for customer-visible webhook activity.

These helpers run before persistence and again at read/export boundaries so
legacy records cannot silently bypass the log disclosure policy.
"""

import ipaddress
import json
import re
from email.utils import format_datetime, parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

from .security import public_destination_address, public_destination_host

REDACTED = "[REDACTED]"
OMITTED = "[Non-JSON response omitted for credential safety]"
# Diagnostics never need to scan more than the maximum admitted payload.
# Refuse oversized text whole rather than leak a clipped credential prefix.
MAX_DIAGNOSTIC_SOURCE_CHARS = 256 * 1024
SENSITIVE_NAMES = {
    "authorization",
    "proxy_authorization",
    "cookie",
    "set_cookie",
    "password",
    "passwd",
    "passphrase",
    "secret",
    "signing_secret",
    "signature",
    "client_secret",
    "api_key",
    "apikey",
    "access_key",
    "private_key",
    "public_key",
    "token",
    "access_token",
    "refresh_token",
    "id_token",
    "session",
    "session_id",
    "jwt",
    "credential",
    "card_number",
    "card",
    "cvv",
    "cvc",
    "security_code",
    "pin",
    "otp",
    "one_time_password",
    "verification_code",
    "authorization_code",
    "national_id",
    "passport",
    "ssn",
    "email",
    "phone",
    "telephone",
    "address",
    "iban",
    "account_number",
    "bank_account",
}
SENSITIVE_SUFFIXES = (
    "_secret",
    "_token",
    "_password",
    "_credential",
    "_api_key",
    "_private_key",
)
SAFE_REQUEST_HEADERS = {
    "content-type",
    "user-agent",
    "x-webhook-id",
    "x-webhook-event",
    "x-webhook-timestamp",
    "webhook-id",
    "webhook-timestamp",
    "accept",
    "x-request-id",
}
SAFE_RESPONSE_HEADERS = {
    "content-type",
    "content-length",
    "retry-after",
    "x-request-id",
}
PRIVATE_HEADERS = {
    "authorization",
    "proxy-authorization",
    "x-api-key",
    "x-webhook-signature",
    "webhook-signature",
    "cookie",
    "set-cookie",
}
# One list for diagnostics, support ingress, stored transcripts and generated
# support output. Every bearer issuer has a dedicated shape; payment references
# (whr_...) and public key identifiers (whk_...) are deliberately not bearers.
# Do not end URL-safe/base64 credentials with a word boundary: '-' and '='
# are valid terminal characters, and a boundary permits partial redaction.
_HOOKSTRIDE_CREDENTIAL = (
    r"\b(?:whr(?:ks?|ctl|sam|r)_[a-f0-9]{8,32}_[A-Za-z0-9_-]+|"
    r"(?:whdr|whpc|whmtls|whrr|whprobe|whtest)_[a-f0-9]{64,}|"
    r"whpor_[A-Za-z0-9_-]{43,}|whsec_[A-Za-z0-9+/=]+)"
)
HOOKSTRIDE_CREDENTIAL_PATTERN = re.compile(_HOOKSTRIDE_CREDENTIAL, re.I)
CREDENTIAL_PATTERN = re.compile(
    r"(?i)(bearer\s+)[^\s,;]+|"
    + _HOOKSTRIDE_CREDENTIAL
    + r"|\b(?:sk_(?:live|test)_[A-Za-z0-9_-]+|"
    r"gh[pousr]_[A-Za-z0-9_-]+|xox[baprs]-[A-Za-z0-9_-]+)|"
    r"(?i:\b(?:token|secret|password|api_key|authorization)\s*[:=]\s*)[^\s,;]+"
)
URL_PATTERN = re.compile(r"https?://[^\s<>'\"]+", re.I)
SAFE_SHORT_RESPONSE = {
    "ok",
    "accepted",
    "success",
    "received",
    "no content",
    "webhook received",
}


def sensitive_key(key: str) -> bool:
    # Handle API_KEY, APIKey, apiKey, and ACCESS_TOKEN consistently.
    key = str(key).replace("-", "_")
    # Split ASCII acronym and camel-case boundaries in one linear scan.
    # Backtracking over a long all-uppercase key used to take quadratic time.
    parts = []
    for index, char in enumerate(key):
        if index and "A" <= char <= "Z":
            previous = key[index - 1]
            following = key[index + 1] if index + 1 < len(key) else ""
            if ("a" <= previous <= "z" or "0" <= previous <= "9") or (
                "A" <= previous <= "Z" and "a" <= following <= "z"
            ):
                parts.append("_")
        parts.append(char)
    normalized = "".join(parts).lower()
    return normalized in SENSITIVE_NAMES or normalized.endswith(SENSITIVE_SUFFIXES)


def bounded(value: str, limit: int) -> str:
    """Include the truncation marker in the DB column's max_length."""
    marker = "[TRUNCATED]"
    if len(value) <= limit:
        return value
    if limit <= len(marker):
        return marker[:limit]
    return value[: limit - len(marker)] + marker


# Log URL paths are untrusted credentials by default. Keep only structural
# route segments, never opaque per-tenant IDs or capability-bearing paths.
SAFE_PATH_SEGMENTS = {
    "api",
    "v1",
    "v2",
    "v3",
    "webhook",
    "webhooks",
    "hook",
    "hooks",
    "events",
    "event",
    "receive",
    "ingest",
    "callback",
    "callbacks",
    "delivery",
    "deliveries",
    "stripe",
    "github",
    "paystack",
}


def safe_url(raw: str) -> str:
    value = str(raw)
    if len(value) > 8192:
        return REDACTED
    try:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return "[Invalid URL]"
        host = parts.hostname
        if not public_destination_host(host) or CREDENTIAL_PATTERN.search(host):
            return REDACTED
        if ":" in host:
            host = "[" + host + "]"
        if parts.port:
            host += ":" + str(parts.port)
        path = "/".join(
            (
                segment
                if segment.lower() in SAFE_PATH_SEGMENTS or not segment
                else REDACTED
            )
            for segment in parts.path.split("/")
        )
        if parts.query:
            path += "?[REDACTED]"
        return bounded(urlunsplit((parts.scheme, host, path, "", "")), 600)
    except ValueError, TypeError:
        return "[Invalid URL]"


# Diagnostic text may include an internal address outside a URL. Parse
# bounded literal candidates, and never resolve a customer/log-supplied host.
_IPV4_LITERAL = re.compile(r"(?<![A-Za-z0-9_.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![A-Za-z0-9_.])")
_IPV6_LITERAL = re.compile(
    r"(?<![A-Za-z0-9_:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}"
    r"(?:%[A-Za-z0-9_.-]{1,64})?(?![0-9A-Fa-f:])"
)
# A maximal host-like token is visited exactly once. Do not repeatedly retry
# overlapping labels or resolve diagnostic destinations.
_HOSTLIKE_TOKEN = re.compile(r"[A-Za-z0-9.-]+")


def _redact_internal_hostname(match):
    original = match.group(0)
    labels = original.lower().split(".")
    for index, label in enumerate(labels):
        # Keep bare local host guidance protected; hyphens are word
        # boundaries in the previous policy, so do not reveal partial names.
        if "localhost" in label.split("-"):
            return REDACTED
        first = label.split("-", 1)[0]
        if index and labels[index - 1] and first in {"local", "internal", "test", "invalid"}:
            return REDACTED
        if index and labels[index - 1] == "home" and first == "arpa":
            return REDACTED
    return original


def _redact_network_literals(raw: str) -> str:
    if len(raw) > MAX_DIAGNOSTIC_SOURCE_CHARS:
        return "[TRUNCATED]"

    def checked(match):
        literal = match.group(0)
        try:
            address = ipaddress.ip_address(literal)
        except ValueError:
            return literal
        return literal if public_destination_address(address) else REDACTED

    raw = _IPV4_LITERAL.sub(checked, raw)
    raw = _IPV6_LITERAL.sub(checked, raw)
    return _HOSTLIKE_TOKEN.sub(_redact_internal_hostname, raw)


def safe_text(value: object, *, limit: int = 1024) -> str:
    raw = str(value or "")
    if len(raw) > MAX_DIAGNOSTIC_SOURCE_CHARS:
        return "[TRUNCATED]"
    raw = URL_PATTERN.sub(lambda m: safe_url(m.group(0)), raw)
    raw = CREDENTIAL_PATTERN.sub(REDACTED, raw)
    raw = _redact_network_literals(raw)
    return bounded(raw, limit)


def _safe_diagnostic_key(key) -> str:
    raw = str(key)
    if len(raw) > MAX_DIAGNOSTIC_SOURCE_CHARS:
        return "[TRUNCATED]"
    return _redact_network_literals(HOOKSTRIDE_CREDENTIAL_PATTERN.sub(REDACTED, raw))[:100]


def safe_value(value: object, *, depth: int = 0):
    if depth > 10:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {
            _safe_diagnostic_key(key): (
                REDACTED
                if len(str(key)) > MAX_DIAGNOSTIC_SOURCE_CHARS or sensitive_key(str(key))
                else safe_value(item, depth=depth + 1)
            )
            for key, item in list(value.items())[:100]
        }
    if isinstance(value, (tuple, list)):
        return [safe_value(item, depth=depth + 1) for item in value[:100]]
    if isinstance(value, str):
        return safe_text(value, limit=8192)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return "[UNSUPPORTED]"


# Only known protocol metadata is displayed. Opaque allowed headers are
# represented as redacted presence, not an arbitrary receiver-controlled value.
_SAFE_MEDIA_TYPES = {
    "application/json", "application/problem+json", "application/octet-stream",
    "application/x-www-form-urlencoded", "text/plain", "text/html", "*/*",
}
_CANONICAL_UUID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z", re.I,
)


def safe_payload_preview(value: object) -> str | None:
    """A tiny, redacted display-only snippet; not a payload search oracle."""
    try:
        encoded = json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        if len(encoded) > 4096:
            return None
        redacted = json.dumps(safe_value(value), ensure_ascii=True, separators=(",", ":"))
        return redacted if len(redacted) <= 320 else redacted[:320] + "…"
    except (ValueError, TypeError, RecursionError):
        return None


def _diagnostic_header_value(name, value):
    raw = str(value)
    if len(raw) > 1024:
        return REDACTED
    raw = raw.strip()
    if name in {"content-type", "accept"}:
        media = raw.split(";", 1)[0].strip().lower()
        return media if media in _SAFE_MEDIA_TYPES else REDACTED
    if name in {"content-length", "x-webhook-timestamp", "webhook-timestamp"}:
        return raw if re.fullmatch(r"[0-9]{1,20}", raw) else REDACTED
    if name in {"x-webhook-id", "webhook-id"}:
        return raw if _CANONICAL_UUID.fullmatch(raw) else REDACTED
    if name == "retry-after":
        if re.fullmatch(r"[0-9]{1,10}", raw):
            return raw
        try:
            parsed = parsedate_to_datetime(raw)
            return format_datetime(parsed, usegmt=True)
        except (ValueError, TypeError, OverflowError):
            return REDACTED
    return REDACTED


def safe_headers(headers, *, response: bool = False) -> dict:
    allowed = SAFE_RESPONSE_HEADERS if response else SAFE_REQUEST_HEADERS
    result = {}
    for name, value in headers.items():
        normalized = str(name).lower()
        if normalized in PRIVATE_HEADERS:
            result[str(name)] = REDACTED
        elif normalized in allowed and not sensitive_key(normalized):
            result[str(name)] = _diagnostic_header_value(normalized, value)
    return result


def safe_body(value: object, *, limit: int = 8192) -> str:
    """Capture only redacted JSON or an explicitly safe, trivial text response."""
    if value is None or value == b"" or value == "":
        return ""
    if isinstance(value, (str, bytes)) and len(value) > MAX_DIAGNOSTIC_SOURCE_CHARS:
        return "[TRUNCATED]"
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    if isinstance(value, (dict, list)):
        data = value
    else:
        try:
            data = json.loads(str(value))
        except json.JSONDecodeError, ValueError, TypeError:
            plain = str(value).strip()
            return plain if plain.lower() in SAFE_SHORT_RESPONSE else OMITTED
    result = json.dumps(safe_value(data), ensure_ascii=True, separators=(",", ":"))
    return result[:limit] + ("[TRUNCATED]" if len(result) > limit else "")
