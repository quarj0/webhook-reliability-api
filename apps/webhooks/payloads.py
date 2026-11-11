"""Shared JSON validation before persistence, metering, or delivery."""

import json

from django.conf import settings
from django.core.exceptions import ValidationError
from rest_framework import serializers


def validate_event_type(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 160
        or any(not 32 <= ord(character) <= 126 for character in value)
    ):
        raise ValidationError(
            "Event type must use 1 to 160 printable ASCII characters without controls."
        )


def encode_json_payload(value) -> bytes:
    """Require finite JSON, UTF-8 scalar values, and PostgreSQL-safe strings."""
    encoded = json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    # JSON can escape U+0000, but PostgreSQL JSONB cannot store it. Inspect
    # decoded strings so literal text such as r"\u0000" remains valid.
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str) and "\x00" in item:
            raise ValueError("JSON strings must not contain null characters.")
        if isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
    return encoded


def validate_event_payload(value):
    try:
        encoded = encode_json_payload(value)
    except (ValueError, TypeError, RecursionError) as exc:
        raise serializers.ValidationError(
            "Payload must be finite UTF-8 JSON without null characters."
        ) from exc
    if len(encoded) > settings.WEBHOOK_MAX_PAYLOAD_BYTES:
        raise serializers.ValidationError(
            f"Payload exceeds {settings.WEBHOOK_MAX_PAYLOAD_BYTES} bytes."
        )
    return value
