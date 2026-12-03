"""Safe, bounded JSON delivery formats; no eval, templates, or arbitrary code."""

import json
import re

from django.conf import settings

SEGMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
FORBIDDEN = {"__proto__", "prototype", "constructor"}
EVENT_FIELDS = {"event.id", "event.type", "event.created_at"}


class InvalidDeliveryContract(ValueError):
    pass


def _segments(value, *, maximum=6):
    if not isinstance(value, str) or not value or len(value) > 160:
        raise InvalidDeliveryContract(
            "Field path must be a nonempty string under 161 characters."
        )
    parts = value.split(".")
    if not 1 <= len(parts) <= maximum or any(
        not SEGMENT.fullmatch(part) or part in FORBIDDEN for part in parts
    ):
        raise InvalidDeliveryContract("Field path contains unsupported components.")
    return parts


def _source_path(value):
    parts = _segments(value, maximum=8)
    if value not in EVENT_FIELDS and parts[0] != "payload":
        raise InvalidDeliveryContract(
            "Source must be event.id, event.type, event.created_at or payload.*."
        )


def _scalar(literal):
    if literal is not None and type(literal) not in (str, int, float, bool):
        raise InvalidDeliveryContract("Only scalar JSON constants are allowed.")
    if isinstance(literal, str) and len(literal) > 255:
        raise InvalidDeliveryContract("Constant text is too long.")


def validate_field_map(value, *, allow_fallback=False):
    """Accept only simple bounded data projections; never interpreted expressions."""
    if not isinstance(value, dict) or not 1 <= len(value) <= 24:
        raise InvalidDeliveryContract("Mapping needs 1 to 24 destination fields.")
    result = {}
    output_paths = []
    for destination, expression in value.items():
        target = _segments(destination, maximum=5)
        for existing in output_paths:
            if target[: len(existing)] == existing or existing[: len(target)] == target:
                raise InvalidDeliveryContract(
                    "Destination mapping fields cannot overlap."
                )
        output_paths.append(target)
        if isinstance(expression, str):
            _source_path(expression)
        elif isinstance(expression, dict) and set(expression) == {"const"}:
            _scalar(expression["const"])
        elif allow_fallback and isinstance(expression, dict) and set(expression) in (
            {"coalesce"}, {"coalesce", "default"},
        ):
            sources = expression["coalesce"]
            if not isinstance(sources, list) or not 1 <= len(sources) <= 4:
                raise InvalidDeliveryContract("Coalesce needs 1 to 4 source paths.")
            for source in sources:
                _source_path(source)
            if len(set(sources)) != len(sources):
                raise InvalidDeliveryContract("Coalesce paths must be distinct.")
            _scalar(expression.get("default"))
        else:
            raise InvalidDeliveryContract(
                "Map each field to a source path or scalar constant."
            )
        result[destination] = expression
    if len(json.dumps(result, allow_nan=False)) > 4096:
        raise InvalidDeliveryContract("Field map is too large.")
    return result


def _get(data, path):
    current = data
    for segment in path:
        if not isinstance(current, dict) or segment not in current:
            return None
        current = current[segment]
    return current


def render_body(event, payload_format="envelope", field_map=None):
    envelope = {
        "id": str(event.id),
        "type": event.event_type,
        "created_at": event.created_at.isoformat(),
        "data": event.payload,
    }
    if payload_format == "envelope":
        content = envelope
    elif payload_format == "raw":
        content = event.payload
    elif payload_format == "mapped":
        # Existing immutable snapshots must retain their meaning after disabling admission.
        mapping = validate_field_map(field_map, allow_fallback=True)
        available = {
            "event": {
                "id": str(event.id),
                "type": event.event_type,
                "created_at": event.created_at.isoformat(),
            },
            "payload": event.payload,
        }
        content = {}
        for key, expression in mapping.items():
            if isinstance(expression, str):
                value = _get(available, expression.split("."))
            elif "const" in expression:
                value = expression["const"]
            else:
                value = expression.get("default")
                for source in expression["coalesce"]:
                    candidate = _get(available, source.split("."))
                    if candidate is not None:
                        value = candidate
                        break
            target = content
            parts = key.split(".")
            for segment in parts[:-1]:
                target = target.setdefault(segment, {})
            target[parts[-1]] = value
    else:
        raise InvalidDeliveryContract("Unsupported destination payload format.")

    body = json.dumps(
        content,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    if len(body) > settings.WEBHOOK_MAX_PAYLOAD_BYTES + 1024:
        raise InvalidDeliveryContract(
            "Rendered delivery exceeds the maximum body size."
        )
    return body
