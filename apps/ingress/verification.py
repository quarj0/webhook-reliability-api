"""Raw-body provider signature verification and predictable event normalization."""

import hashlib
import hmac
import json
import re
import time

from django.core.exceptions import ValidationError

from apps.billing.signatures import verify_paystack_signature
from apps.webhooks.payloads import encode_json_payload, validate_event_type

from .models import IncomingSource
from .route_conditions import advanced_route_available, conditions_match


class InvalidSignature(Exception):
    pass


class InvalidPayload(Exception):
    pass


def _digest(secret: str, body: bytes, algorithm) -> str:
    return hmac.new(secret.encode("utf-8"), body, algorithm).hexdigest()


def verify_signature(source: IncomingSource, headers, body: bytes) -> None:
    """All checks operate on the unmodified request body and use constant-time comparison."""
    secret = source.get_signing_secret()
    provider = source.provider
    if provider == IncomingSource.Provider.PAYSTACK:
        valid = verify_paystack_signature(
            body, headers,
            webhook_secret=secret if secret.startswith("whsec_") else "",
            legacy_secret=secret if not secret.startswith("whsec_") else "",
        )
    elif provider == IncomingSource.Provider.GITHUB:
        supplied = headers.get("x-hub-signature-256", "")
        expected = "sha256=" + _digest(secret, body, hashlib.sha256)
        valid = hmac.compare_digest(expected, supplied)
    elif provider == IncomingSource.Provider.CUSTOM:
        # Timestamp-bound authentication prevents indefinite reuse of captured bodies.
        stamp = headers.get("x-webhook-timestamp", "")
        try:
            ts = (
                int(stamp)
                if stamp.isascii() and stamp.isdecimal() and len(stamp) <= 12
                else 0
            )
        except ValueError, AttributeError, TypeError:
            ts = 0
        supplied = headers.get("x-webhook-signature", "")
        expected = "sha256=" + _digest(
            secret, stamp.encode("utf-8") + b"." + body, hashlib.sha256
        )
        valid = abs(time.time() - ts) <= 300 and hmac.compare_digest(expected, supplied)
    elif provider == IncomingSource.Provider.STRIPE:
        header = headers.get("stripe-signature", "")
        parts = [
            part.strip().split("=", 1) for part in header.split(",") if "=" in part
        ]
        timestamp = next((value for key, value in parts if key == "t"), "")
        signatures = [value for key, value in parts if key == "v1"]
        try:
            integer_timestamp = (
                int(timestamp)
                if timestamp.isascii()
                and timestamp.isdecimal()
                and len(timestamp) <= 12
                else 0
            )
        except ValueError, AttributeError, TypeError:
            integer_timestamp = 0
        # The Stripe signing scheme binds the body to a recent timestamp.
        within_window = abs(time.time() - integer_timestamp) <= 300
        expected = _digest(
            secret,
            timestamp.encode("ascii", errors="replace") + b"." + body,
            hashlib.sha256,
        )
        valid = bool(
            within_window
            and any(hmac.compare_digest(expected, value) for value in signatures)
        )
    else:
        valid = False
    if not valid:
        raise InvalidSignature("Missing or invalid webhook signature.")


def _path(data, dotted_path: str):
    current = data
    for piece in dotted_path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(piece)
    return current


def parse_message(source: IncomingSource, headers, body: bytes):
    def reject_non_json_constant(value):
        raise ValueError(f"Invalid JSON constant: {value}")

    try:
        data = json.loads(body, parse_constant=reject_non_json_constant)
        encode_json_payload(data)
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise InvalidPayload("Webhook payload must be valid UTF-8 JSON.") from exc
    if not isinstance(data, dict):
        raise InvalidPayload("Webhook payload must be a JSON object.")

    provider = source.provider
    if provider == IncomingSource.Provider.GITHUB:
        # X-GitHub-Event is not covered by GitHub's body signature.
        # Use an authenticated static category; JSON selectors can refine routing.
        event_type = "github.event"
        # GitHub's delivery ID header is not part of the signed body.
        # Use the body digest as the deduplication key to prevent header
        # rewriting from replaying the same signed payload.
        external_id = None
    elif provider == IncomingSource.Provider.PAYSTACK:
        event_type = data.get("event")
        # Paystack has no universally unique delivery ID; stable raw-body hash
        # deduplicates byte-for-byte retries without assuming a reference is unique.
        external_id = None
    else:
        event_type = data.get("type") or data.get("event_type")
        # Custom X-Webhook-Id is also outside the signed HMAC payload.
        # Only trust an ID inside the signed body (or its raw-body hash).
        external_id = data.get("id")

    if not isinstance(event_type, str) or not (1 <= len(event_type) <= 160):
        raise InvalidPayload("A valid event type is required.")
    try:
        validate_event_type(event_type)
    except ValidationError as exc:
        raise InvalidPayload(exc.messages[0]) from exc
    if external_id is not None and (
        not isinstance(external_id, str) or not (1 <= len(external_id) <= 255)
    ):
        raise InvalidPayload("Event ID must be a string of 1–255 characters.")

    if source.reference_path:
        reference = _path(data, source.reference_path)
    else:
        reference = (
            _path(data, "data.reference")
            or _path(data, "data.object.metadata.reference")
            or _path(data, "reference")
        )
    if not isinstance(reference, str) or len(reference) > 255:
        reference = ""

    content_hash = hashlib.sha256(body).hexdigest()
    return {
        "payload": data,
        "event_type": event_type,
        "external_id": external_id or content_hash,
        "reference": reference,
        "content_hash": content_hash,
    }


def event_pattern_matches(pattern: str, event_type: str) -> bool:
    # A trailing wildcard is the only special character allowed in a route.
    return pattern == "*" or (
        event_type.startswith(pattern[:-1])
        if pattern.endswith("*")
        else event_type == pattern
    )


def valid_event_pattern(pattern: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._:\-]+\*?|\*", pattern))


def valid_match_path(path: str) -> bool:
    return bool(
        re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*", path)
    )


def matches_route(route, data: dict, event_type: str, *, advanced_available=None) -> bool:
    if any(getattr(route, field, None) for field in (
        "condition_pattern", "conditions", "condition_signature",
    )):
        return (
            bool(route.condition_pattern and route.conditions and route.condition_signature)
            and valid_event_pattern(route.condition_pattern)
            and not (route.event_pattern or route.match_path or route.match_value)
            and event_pattern_matches(route.condition_pattern, event_type)
            and (
                advanced_route_available(route.source) if advanced_available is None
                else advanced_available
            )
            and conditions_match(route.conditions, data)
        )
    if not event_pattern_matches(route.event_pattern, event_type):
        return False
    if route.match_path:
        value = _path(data, route.match_path)
        return isinstance(value, str) and value == route.match_value
    return True
