"""Read-only bridge to the separately deployed Go history integration."""

from importlib import import_module
from math import isfinite
from types import SimpleNamespace
from uuid import UUID

from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import APIException, ValidationError

from apps.support.api import redact_stored_text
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


def queue_snapshot(reader, project):
    """Project queue gauges from the existing scoped Go metrics authority."""
    # The gauge captures all current work, independently of the cohort window.
    # Request the smallest cohort so this read does not gather fleet history.
    snapshot = reader.delivery_metrics(project, "1")
    if not isinstance(snapshot, dict) or snapshot.get("project") != str(project.pk):
        raise HistoryUnavailable
    queue = snapshot.get("queue")
    window = snapshot.get("window")
    if not isinstance(queue, dict) or not isinstance(window, dict):
        raise HistoryUnavailable
    try:
        result = {
            name: integer(queue[field])
            for name, field in (
                ("due", "due_pending"), ("scheduled", "scheduled_pending"),
                ("delivering", "delivering"), ("expired", "expired_leases"),
            )
        }
        as_of = timestamp(window["end"])
        oldest = queue["oldest_due_wait_seconds"]
    except KeyError:
        raise HistoryUnavailable from None
    if (
        as_of is None or None in result.values() or result["expired"] > result["delivering"]
        or (oldest is None) != (result["due"] == 0)
        or (oldest is not None and (
            type(oldest) not in (float, int) or oldest < 0 or oldest > 2**53 - 1
            or not isfinite(oldest)
        ))
    ):
        raise HistoryUnavailable
    return {
        "projectId": str(project.pk),
        "data_source": "go",
        "scope": "project",
        "as_of": as_of,
        "queue": {**result, "oldest_due_seconds": int(oldest) if oldest is not None else None},
    }


def _uuid(value):
    return str(UUID(value))


def polling_groups(reader, project, destination, after=""):
    try:
        destination = _uuid(destination)
        after = _uuid(after) if after else ""
    except (ValueError, TypeError, AttributeError):
        raise ValidationError("Invalid polling destination or cursor.") from None
    value = reader._read(
        project, f"ops/polling/destinations/{destination}/groups/",
        {"after": after} if after else None, event=True,
    )
    if (
        not isinstance(value, dict) or type(value.get("contractVersion")) is not int
        or value["contractVersion"] != 1 or value.get("project") != str(project.pk)
        or value.get("destination") != destination
    ):
        raise HistoryUnavailable
    as_of = timestamp(value.get("asOf"))
    groups = value.get("groups")
    if as_of is None or not isinstance(groups, list) or len(groups) > 20:
        raise HistoryUnavailable
    projected = []
    previous = after
    try:
        for group in groups:
            group_id = _uuid(group["id"])
            floor = group["floor"]
            name = group["group"]
            health = group["health"]
            backlog = integer(group["backlog"], 1000)
            lower_bound = group["backlogLowerBound"]
            oldest = integer(group["oldestSec"])
            if (
                group_id <= previous or not isinstance(name, str) or not 1 <= len(name) <= 120
                or not isinstance(floor, str) or not floor.isascii() or not floor.isdecimal()
                or not 0 < len(floor) <= 19 or not 0 < int(floor) < 2**63
                or health not in (None, "Gap risk")
                or (backlog is None and lower_bound != 1001)
                or (backlog is not None and lower_bound is not None)
                or (oldest is None) != (backlog == 0)
            ):
                raise HistoryUnavailable
            projected.append({
                "id": group_id,
                "group": redact_stored_text(name),
                "backlog": backlog,
                "backlogLowerBound": lower_bound,
                "oldestSec": oldest,
                "floor": floor,
                "health": health,
            })
            previous = group_id
        cursor = value["next"]
        if cursor is not None and (len(groups) != 20 or cursor != previous):
            raise HistoryUnavailable
    except (KeyError, TypeError, AttributeError, ValueError):
        raise HistoryUnavailable from None
    return {
        "contractVersion": 1,
        "scope": "destination",
        "projectId": str(project.pk),
        "destinationId": destination,
        "data_source": "go",
        "as_of": as_of,
        "pollingStreams": [
            {"ws": redact_stored_text(project.account.name), **group} for group in projected
        ],
        "next": cursor,
    }
