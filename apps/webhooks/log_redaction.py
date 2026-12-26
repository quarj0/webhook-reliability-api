"""Redacted, bounded diagnostics for customer-visible webhook activity.

These helpers run before persistence and again at read/export boundaries so
legacy records cannot silently bypass the log disclosure policy.
"""

import json
import re
from urllib.parse import urlsplit, urlunsplit

REDACTED = "[REDACTED]"
OMITTED = "[Non-JSON response omitted for credential safety]"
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
    r"gh[pousr]_[A-Za-z0-9_-]+|xox[baprs]-[A-Za-z0-9_-]+)\b|"
    r"(?i:\b(?:token|secret|password|api_key|authorization)\s*[:=]\s*)[^\s,;]+"
)
URL_PATTERN = re.compile(r"https?://[^\s<>'\"]+")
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
    try:
        parts = urlsplit(str(raw))
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return "[Invalid URL]"
        host = parts.hostname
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


def safe_text(value: object, *, limit: int = 1024) -> str:
    raw = str(value or "")
    raw = URL_PATTERN.sub(lambda m: safe_url(m.group(0)), raw)
    raw = CREDENTIAL_PATTERN.sub(REDACTED, raw)
    return bounded(raw, limit)


def safe_value(value: object, *, depth: int = 0):
    if depth > 10:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {
            bounded(HOOKSTRIDE_CREDENTIAL_PATTERN.sub(REDACTED, str(key)), 100): (
                REDACTED
                if sensitive_key(str(key))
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


def safe_headers(headers, *, response: bool = False) -> dict:
    allowed = SAFE_RESPONSE_HEADERS if response else SAFE_REQUEST_HEADERS
    result = {}
    for name, value in headers.items():
        normalized = str(name).lower()
        if normalized in PRIVATE_HEADERS:
            result[str(name)] = REDACTED
        elif normalized in allowed and not sensitive_key(normalized):
            result[str(name)] = safe_text(value, limit=300)
    return result


def safe_body(value: object, *, limit: int = 8192) -> str:
    """Capture only redacted JSON or an explicitly safe, trivial text response."""
    if value is None or value == b"" or value == "":
        return ""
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
