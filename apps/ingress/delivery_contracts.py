"""Safe, bounded JSON delivery formats; no eval, templates, or arbitrary code."""

import json
import re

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


def validate_field_map(value):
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
            parts = _segments(expression, maximum=8)
            if expression not in EVENT_FIELDS and parts[0] != "payload":
                raise InvalidDeliveryContract(
                    "Source must be event.id, event.type, event.created_at or payload.*."
                )
        elif isinstance(expression, dict) and set(expression) == {"const"}:
            literal = expression["const"]
            if literal is not None and type(literal) not in (str, int, float, bool):
                raise InvalidDeliveryContract("Only scalar JSON constants are allowed.")
            if isinstance(literal, str) and len(literal) > 255:
                raise InvalidDeliveryContract("Constant text is too long.")
        else:
            raise InvalidDeliveryContract(
                "Map each field to a source path or scalar constant."
            )
        result[destination] = expression
    if len(json.dumps(result, allow_nan=False)) > 4096:
        raise InvalidDeliveryContract("Field map is too large.")
    return result
