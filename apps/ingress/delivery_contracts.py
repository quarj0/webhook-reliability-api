"""Safe, bounded JSON delivery formats; no eval, templates, or arbitrary code."""

import json
import math
import string
from enum import StrEnum

from django.conf import settings

SEGMENT_START = frozenset(string.ascii_letters + "_")
SEGMENT_TAIL = SEGMENT_START | frozenset(string.digits)
FORBIDDEN = {"__proto__", "prototype", "constructor"}
EVENT_FIELDS = {"event.id", "event.type", "event.created_at"}


class InvalidDeliveryContract(ValueError):
    pass


class FieldMapError(StrEnum):
    PATH_LENGTH = "Field path must be a nonempty string under 161 characters."
    PATH_COMPONENTS = "Field path contains unsupported components."
    MAPPING_COUNT = "Mapping needs 1 to 24 destination fields."
    MAPPING_OVERLAP = "Destination mapping fields cannot overlap."
    SOURCE_PATH = "Source must be event.id, event.type, event.created_at or payload.*."
    CONST_TYPE = "Only scalar JSON constants are allowed."
    CONST_NUMBER = "Constant number must be finite."
    CONST_LENGTH = "Constant text is too long."
    EXPRESSION = "Map each field to a source path or scalar constant."
    JSON = "Invalid JSON field map."
    MAPPING_SIZE = "Field map is too large."


class InvalidFieldMap(InvalidDeliveryContract):
    def __init__(self, reason: FieldMapError):
        self.reason = reason
        super().__init__(reason.value)


def field_map_error_message(error: InvalidDeliveryContract) -> str:
    # Preserve actionable validation details exclusively from the closed
    # vocabulary. Unknown or arbitrary exception text is never returned.
    if not isinstance(error, InvalidFieldMap):
        return FieldMapError.JSON.value
    match error.reason:
        case FieldMapError.PATH_LENGTH:
            return FieldMapError.PATH_LENGTH.value
        case FieldMapError.PATH_COMPONENTS:
            return FieldMapError.PATH_COMPONENTS.value
        case FieldMapError.MAPPING_COUNT:
            return FieldMapError.MAPPING_COUNT.value
        case FieldMapError.MAPPING_OVERLAP:
            return FieldMapError.MAPPING_OVERLAP.value
        case FieldMapError.SOURCE_PATH:
            return FieldMapError.SOURCE_PATH.value
        case FieldMapError.CONST_TYPE:
            return FieldMapError.CONST_TYPE.value
        case FieldMapError.CONST_NUMBER:
            return FieldMapError.CONST_NUMBER.value
        case FieldMapError.CONST_LENGTH:
            return FieldMapError.CONST_LENGTH.value
        case FieldMapError.EXPRESSION:
            return FieldMapError.EXPRESSION.value
        case FieldMapError.MAPPING_SIZE:
            return FieldMapError.MAPPING_SIZE.value
        case _:
            return FieldMapError.JSON.value


def _segments(value, *, maximum=6):
    if not isinstance(value, str) or not value or len(value) > 160:
        raise InvalidFieldMap(FieldMapError.PATH_LENGTH)
    parts = value.split(".")
    if not 1 <= len(parts) <= maximum or any(
        not part or part[0] not in SEGMENT_START or not SEGMENT_TAIL.issuperset(part[1:])
        or part in FORBIDDEN for part in parts
    ):
        raise InvalidFieldMap(FieldMapError.PATH_COMPONENTS)
    return parts


def validate_field_map(value):
    """Accept only simple bounded data projections; never interpreted expressions."""
    if not isinstance(value, dict) or not 1 <= len(value) <= 24:
        raise InvalidFieldMap(FieldMapError.MAPPING_COUNT)
    result = {}
    output_paths = []
    for destination, expression in value.items():
        target = _segments(destination, maximum=5)
        for existing in output_paths:
            if target[: len(existing)] == existing or existing[: len(target)] == target:
                raise InvalidFieldMap(FieldMapError.MAPPING_OVERLAP)
        output_paths.append(target)
        if isinstance(expression, str):
            parts = _segments(expression, maximum=8)
            if expression not in EVENT_FIELDS and parts[0] != "payload":
                raise InvalidFieldMap(FieldMapError.SOURCE_PATH)
        elif isinstance(expression, dict) and set(expression) == {"const"}:
            literal = expression["const"]
            if literal is not None and type(literal) not in (str, int, float, bool):
                raise InvalidFieldMap(FieldMapError.CONST_TYPE)
            if type(literal) is float and not math.isfinite(literal):
                raise InvalidFieldMap(FieldMapError.CONST_NUMBER)
            if isinstance(literal, str) and len(literal) > 255:
                raise InvalidFieldMap(FieldMapError.CONST_LENGTH)
        else:
            raise InvalidFieldMap(FieldMapError.EXPRESSION)
        result[destination] = expression
    try:
        encoded = json.dumps(result, allow_nan=False)
    except ValueError:
        raise InvalidFieldMap(FieldMapError.JSON) from None
    if len(encoded) > 4096:
        raise InvalidFieldMap(FieldMapError.MAPPING_SIZE)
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
        mapping = validate_field_map(field_map)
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
            value = (
                _get(available, expression.split("."))
                if isinstance(expression, str)
                else expression["const"]
            )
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
