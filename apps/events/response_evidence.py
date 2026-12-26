"""Validate the fixed Go receiver diagnostic vocabulary again at read/export."""

import json

from apps.webhooks.log_redaction import REDACTED

RESPONSE_BODY_STATES = (
    "redacted_json",
    "safe_text",
    "empty",
    "over_budget",
    "unreadable",
    "unsupported_content",
    "invalid_json",
    "redacted",
)

_SAFE_WORDS = frozenset(
    {
        "ok",
        "success",
        "accepted",
        "error",
        "failed",
        "rejected",
        "bad_request",
        "invalid_request",
        "unauthorized",
        "forbidden",
        "not_found",
        "conflict",
        "duplicate",
        "rate_limited",
        "rate_limit_exceeded",
        "too_many_requests",
        "timeout",
        "unavailable",
        "service_unavailable",
        "internal_server_error",
    }
)
_SAFE_KEYS = frozenset(
    {
        "ok",
        "success",
        "retryable",
        "status",
        "code",
        "error",
        "error_code",
        "message",
    }
)


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate response diagnostic field.")
        value[key] = item
    return value


def _allowed_scalar(key, value):
    if isinstance(value, str):
        return value == REDACTED or value in _SAFE_WORDS
    if type(value) is bool:
        return key in ("ok", "success", "retryable")
    return type(value) is int and key in ("status", "code", "error_code") and 100 <= value <= 599


def safe_go_response_evidence(attempt):
    """Older/malformed receipts must never invent an empty or redacted body."""
    state, body = attempt.get("response_body_state"), attempt.get("response_body")
    http_status = attempt.get("status_code")
    if type(http_status) is not int or not 100 <= http_status <= 599:
        return "", None
    if state not in RESPONSE_BODY_STATES or not isinstance(body, str) or len(body) > 512:
        return "", None
    if state == "safe_text":
        return (body, state) if body in _SAFE_WORDS else ("", None)
    if state == "redacted_json":
        try:
            value = json.loads(body, object_pairs_hook=_unique_object)
        except ValueError, TypeError, RecursionError:
            return "", None
        if not isinstance(value, dict) or not value or not set(value) <= _SAFE_KEYS:
            return "", None
        if any(not _allowed_scalar(key, item) for key, item in value.items()):
            return "", None
        return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True), state
    return ("", state) if not body else ("", None)
