"""Bounded queue gauges from a distinct, function-only Go fleet reader."""

from uuid import UUID

import psycopg
from django.conf import settings
from rest_framework.exceptions import ValidationError

from .go_diagnostics import HistoryUnavailable, integer, timestamp

_PAGE_SIZE = 20
_QUEUE_LIMIT = 1000


def _canonical_uuid(value):
    candidate = UUID(value)
    if str(candidate) != value:
        raise ValueError
    return candidate


def _read_fleet_queue(after):
    dsn = settings.HOOKSTRIDE_OPS_GO_FLEET_READ_DSN
    try:
        target_id = _canonical_uuid(settings.HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID)
        if not dsn:
            raise ValueError
        with psycopg.connect(dsn, connect_timeout=3) as db:
            db.execute("SET TRANSACTION READ ONLY")
            db.execute("SET LOCAL statement_timeout = '2000ms'")
            row = db.execute(
                "SELECT hookstride_data.ops_fleet_queue_page_v1(%s::uuid, %s::uuid)",
                (target_id, after),
            ).fetchone()
            if row is None:
                raise HistoryUnavailable
            return row[0]
    except (psycopg.Error, ValueError, TypeError, AttributeError):
        raise HistoryUnavailable from None


def _project_queue(project):
    lower_bound = project["queueLowerBound"]
    queue = project["queue"]
    if queue is None and type(lower_bound) is int and lower_bound == _QUEUE_LIMIT + 1:
        return None, lower_bound
    if not isinstance(queue, dict) or lower_bound is not None:
        raise HistoryUnavailable
    metrics = {
        key: integer(queue[key], _QUEUE_LIMIT)
        for key in ("due", "scheduled", "delivering", "expired")
    }
    age = integer(queue["oldest_due_seconds"])
    if (
        None in metrics.values()
        or metrics["expired"] > metrics["delivering"]
        or metrics["due"] + metrics["scheduled"] + metrics["delivering"] > _QUEUE_LIMIT
        or (age is None) != (metrics["due"] == 0)
    ):
        raise HistoryUnavailable
    return {**metrics, "oldest_due_seconds": age}, None


def fleet_queue_page(request):
    cursors = request.query_params.getlist("after")
    try:
        if len(cursors) > 1 or {"project", "destination", "page"} & request.query_params.keys():
            raise ValueError
        after = _canonical_uuid(cursors[0]) if cursors else None
    except (ValueError, TypeError, AttributeError):
        raise ValidationError({"after": "Specify at most one Go fleet project cursor."}) from None
    value = _read_fleet_queue(after)
    try:
        if type(value["contractVersion"]) is not int or value["contractVersion"] != 1:
            raise HistoryUnavailable
        observed = timestamp(value["asOf"])
        projects = value["projects"]
        if observed is None or not isinstance(projects, list) or len(projects) > _PAGE_SIZE:
            raise HistoryUnavailable
        result = []
        previous = after
        for project in projects:
            project_id = _canonical_uuid(project["projectId"])
            if previous is not None and project_id <= previous:
                raise HistoryUnavailable
            queue, lower_bound = _project_queue(project)
            result.append({
                "projectId": str(project_id), "queue": queue, "queueLowerBound": lower_bound,
            })
            previous = project_id
        next_cursor = value["next"]
        if next_cursor is not None and (len(result) != _PAGE_SIZE or next_cursor != str(previous)):
            raise HistoryUnavailable
    except (KeyError, ValueError, TypeError, AttributeError):
        raise HistoryUnavailable from None
    return {
        "scope": "go_fleet_queue_page",
        "data_source": "go",
        "coverage": "active_commissioned_production_outbox",
        "as_of": observed,
        "projects": result,
        "next": next_cursor,
    }
