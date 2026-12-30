"""Read-only bridge to the separately deployed Go history integration."""

from importlib import import_module
from types import SimpleNamespace
from uuid import UUID

from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import APIException

from apps.support.diagnostics import classify_delivery_attempt


class HistoryUnavailable(APIException):
    status_code = 503
    default_detail = "Delivery history is unavailable."


def reader_for(project):
    try:
        reader = import_module("apps.events.go_history")
    except ModuleNotFoundError as exc:
        if exc.name != "apps.events.go_history":
            raise
        return None
    return reader if reader.uses_go_history(project) else None


def integer(value, maximum=2**63 - 1):
    if value is None:
        return None
    if type(value) is not int or not 0 <= value <= maximum:
        raise HistoryUnavailable
    return value


def timestamp(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 64:
        raise HistoryUnavailable
    try:
        result = parse_datetime(value)
    except ValueError:
        raise HistoryUnavailable from None
    if result is None or result.tzinfo is None:
        raise HistoryUnavailable
    return result


def event_summary(event):
    try:
        identity = str(UUID(event["id"]))
        state = event["status"]
        if state not in ("pending", "delivering", "delivered", "failed"):
            raise ValueError
        return {
            "id": identity, "status": state,
            "attempt_count": integer(event["attempt_count"]),
            "created_at": timestamp(event["created_at"]),
            "next_attempt_at": timestamp(event.get("next_attempt_at")),
        }
    except (KeyError, TypeError, ValueError, AttributeError):
        raise HistoryUnavailable from None


def recent(reader, project):
    request = SimpleNamespace(
        query_params={}, build_absolute_uri=lambda: "https://ops.hookstride.com/"
    )
    result = reader.event_page(request, project, 20)
    if not isinstance(result, dict):
        raise HistoryUnavailable
    records = result.get("results")
    if not isinstance(records, list) or len(records) > 20:
        raise HistoryUnavailable
    return [event_summary(event) for event in records]


def detail(reader, project, event_id):
    event = reader.event_detail(project, event_id)
    if not isinstance(event, dict):
        raise HistoryUnavailable
    summary = event_summary(event)
    if summary["id"] != str(event_id):
        raise HistoryUnavailable
    records = event.get("attempts")
    if not isinstance(records, list):
        raise HistoryUnavailable
    attempts = []
    for attempt in records[-30:]:
        if not isinstance(attempt, dict):
            raise HistoryUnavailable
        code = integer(attempt.get("status_code"), 999)
        attempts.append({
            "attempt_number": integer(attempt.get("attempt_number")),
            "status_code": code,
            "duration_ms": integer(attempt.get("duration_ms")),
            "created_at": timestamp(attempt.get("created_at")),
            "reason": classify_delivery_attempt(code, attempt.get("error")),
        })
    return {**summary, "attempts": attempts, "data_source": "go"}
