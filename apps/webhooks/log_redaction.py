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
    "authorization", "proxy_authorization", "cookie", "set_cookie",
    "password", "passwd", "passphrase", "secret", "signing_secret",
    "signature", "client_secret", "api_key", "apikey", "access_key",
    "private_key", "public_key", "token", "access_token", "refresh_token",
    "id_token", "session", "session_id", "jwt", "credential",
    "card_number", "card", "cvv", "cvc", "security_code", "pin",
    "national_id", "passport", "ssn", "email", "phone", "telephone",
    "address", "iban", "account_number", "bank_account",
}
SENSITIVE_SUFFIXES = ("_secret", "_token", "_password", "_credential", "_api_key", "_private_key")
SAFE_REQUEST_HEADERS = {
    "content-type", "user-agent", "x-webhook-id", "x-webhook-event",
    "x-webhook-timestamp", "accept", "x-request-id",
}
SAFE_RESPONSE_HEADERS = {"content-type", "content-length", "retry-after", "x-request-id"}
PRIVATE_HEADERS = {
    "authorization", "proxy-authorization", "x-api-key",
    "x-webhook-signature", "cookie", "set-cookie",
}
CREDENTIAL_PATTERN = re.compile(
    r"(?i)(bearer\s+)[^\s,;]+|"
    r"\b(whrk_[a-f0-9]{8,32}_[A-Za-z0-9_-]+|"
    r"sk_(?:live|test)_[A-Za-z0-9_-]+|"
    r"gh[pousr]_[A-Za-z0-9_-]+|"
    r"xox[baprs]-[A-Za-z0-9_-]+)\b|"
    r"(?i:\b(?:token|secret|password|api_key|authorization)\s*[:=]\s*)[^\s,;]+"
)
URL_PATTERN = re.compile(r"https?://[^\s<>'\"]+")
SAFE_SHORT_RESPONSE = {"ok", "accepted", "success", "received", "no content", "webhook received"}


def sensitive_key(key: str) -> bool:
    normalized = re.sub(r"(?<!^)(?=[A-Z])", "_", str(key)).lower().replace("-", "_")
    return normalized in SENSITIVE_NAMES or normalized.endswith(SENSITIVE_SUFFIXES)


def safe_url(raw: str) -> str:
    try:
        parts = urlsplit(str(raw))
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return "[Invalid URL]"
        # Never expose username:password@host or port-embedded credentials.
        host = parts.hostname
        if ":" in host:
            host = "[" + host + "]"
        if parts.port:
            host += ":" + str(parts.port)
        path_parts = []
        previous = ""
        for segment in parts.path.split("/"):
            if (
                sensitive_key(previous)
                or len(segment) >= 24
                or CREDENTIAL_PATTERN.search(segment)
            ):
                segment = REDACTED
            path_parts.append(segment)
            previous = segment
        path = "/".join(path_parts)
        # Query and fragment values can be tokens, including unknown custom names.
        if parts.query:
            path += "?[REDACTED]"
        return urlunsplit((parts.scheme, host, path, "", ""))
    except (ValueError, TypeError):
        return "[Invalid URL]"


def safe_text(value: object, *, limit: int = 1024) -> str:
    raw = str(value or "")
    raw = URL_PATTERN.sub(lambda m: safe_url(m.group(0)), raw)
    raw = CREDENTIAL_PATTERN.sub(REDACTED, raw)
    return raw[:limit] + ("[TRUNCATED]" if len(raw) > limit else "")


def safe_value(value: object, *, depth: int = 0):
    if depth > 10:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {
            str(key)[:100]: (
                REDACTED if sensitive_key(str(key)) else safe_value(item, depth=depth + 1)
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
        except (json.JSONDecodeError, ValueError, TypeError):
            plain = str(value).strip()
            return plain if plain.lower() in SAFE_SHORT_RESPONSE else OMITTED
    result = json.dumps(safe_value(data), ensure_ascii=False, separators=(",", ":"))
    return result[:limit] + ("[TRUNCATED]" if len(result) > limit else "")
