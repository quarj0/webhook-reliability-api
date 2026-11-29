"""Read-only access to Go delivery history after Django checks project membership."""

import json
from contextlib import suppress
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from django.conf import settings
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import APIException, NotFound, ValidationError
from rest_framework.utils.urls import remove_query_param, replace_query_param

from apps.controlplane.go_history_key import history_key_digest
from apps.webhooks.log_redaction import safe_text, safe_url, safe_value
from apps.webhooks.models import Endpoint

_client = httpx.Client(timeout=3.0, follow_redirects=False, trust_env=False)
_max_response_bytes = 2 * 1024 * 1024
_event_fields = (
    "id",
    "endpoint",
    "replayed_from",
    "event_type",
    "status",
    "attempt_count",
    "next_attempt_at",
    "created_at",
    "delivered_at",
)
_attempt_fields = (
    "attempt_number",
    "status_code",
    "duration_ms",
    "internal_pre_dispatch_ms",
    "receiver_response_ms",
    "created_at",
)
_filters = (
    "status",
    "event_type",
    "endpoint",
    "origin",
    "http_status",
    "q",
    "from_date",
    "to_date",
)


class GoHistoryUnavailable(APIException):
    status_code = 503
    default_detail = "Go delivery history is temporarily unavailable."


class GoHistoryReadOnly(APIException):
    status_code = 409
    default_detail = "This staging dashboard has read-only access to Go delivery history."


def uses_go_history(project):
    return str(project.id) == settings.GO_DASHBOARD_PROJECT_ID.lower()


def go_api_url(path, *, base_origin=None):
    base_origin = settings.GO_DASHBOARD_ORIGIN if base_origin is None else base_origin
    origin = urlsplit(base_origin)
    if (
        origin.scheme not in {"http", "https"}
        or not origin.hostname
        or origin.username is not None
        or origin.password is not None
        or origin.query
        or origin.fragment
        or origin.path not in ("", "/")
    ):
        raise ValueError("Invalid private Go API origin")
    return base_origin.rstrip("/") + "/api/v1/" + path


def _read(project, path, params=None, *, event=False):
    token = settings.GO_DASHBOARD_READ_TOKEN
    try:
        history_key_digest(token, project.id)
        with _client.stream(
            "GET",
            go_api_url(path),
            params=params,
            headers={"Authorization": f"Bearer {token}", "X-Hookstride-Project": str(project.id)},
        ) as response:
            if response.headers.get("X-Hookstride-Data-Plane") != "go":
                raise GoHistoryUnavailable
            if event and response.status_code == 404:
                raise NotFound("Event not found.")
            if response.status_code == 400 and params:
                raise ValidationError("Invalid delivery history filters.")
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                if len(body) + len(chunk) > _max_response_bytes:
                    raise GoHistoryUnavailable
                body.extend(chunk)
            value = json.loads(body)
            if not isinstance(value, dict):
                raise GoHistoryUnavailable
            return value
    except httpx.HTTPError, httpx.InvalidURL, ValueError:
        raise GoHistoryUnavailable from None


def _destinations(project, events):
    try:
        ids = [UUID(event["endpoint"]) for event in events]
    except AttributeError, KeyError, TypeError, ValueError:
        raise GoHistoryUnavailable from None
    return {
        str(endpoint.id): endpoint
        for endpoint in Endpoint.objects.filter(project_id=project.id, id__in=ids).only(
            "name", "url"
        )
    }


def _event_summary(event, endpoint):
    try:
        summary = {key: event[key] for key in _event_fields}
    except KeyError, TypeError:
        raise GoHistoryUnavailable from None
    return {
        **summary,
        "event_type": safe_text(event["event_type"], limit=160),
        "destination_name": safe_text(endpoint.name, limit=120) if endpoint else "",
        "origin": (
            "incoming" if event.get("source_id") else "replay" if event["replayed_from"] else "api"
        ),
        "last_error": safe_text(event.get("last_error", "")),
        "api_key_name": "",
        "api_key_identifier": "",
        "client_user_agent": "",
    }


def _event_filters(request):
    filters = {
        key: request.query_params.get(key) for key in _filters if request.query_params.get(key)
    }
    if filters.get("origin", "") not in {"", "api", "incoming", "replay"}:
        raise ValidationError({"origin": "Unknown source type."})
    if "event_type" in filters:
        filters["event_type"] = filters["event_type"].strip()
    if endpoint := filters.get("endpoint"):
        try:
            filters["endpoint"] = str(UUID(endpoint))
        except ValueError:
            raise ValidationError({"endpoint": "Invalid destination UUID."}) from None
    if search := filters.get("q"):
        with suppress(ValueError):
            filters["q"] = str(UUID(search.strip()))
    if source_id := request.query_params.get("source_id"):
        try:
            UUID(source_id)
        except ValueError:
            raise ValidationError({"source_id": "Invalid source UUID."}) from None
        filters["source_id"] = source_id
        filters["origin"] = "incoming"
    return filters


def event_page(request, project, page_size):
    filters = _event_filters(request)
    raw_page = request.query_params.get("page") or "1"
    try:
        page = 1 if raw_page == "last" else int(raw_page)
        offset = (page - 1) * page_size
        if page < 1 or offset > 2**63 - 1:
            raise ValueError
    except ValueError:
        raise NotFound("Invalid page.") from None

    def read_page(start):
        data = _read(project, "events/", {**filters, "limit": page_size, "offset": start})
        count, events = data.get("count"), data.get("results")
        if (
            type(count) is not int
            or count < 0
            or not isinstance(events, list)
            or len(events) > page_size
        ):
            raise GoHistoryUnavailable
        return count, events

    count, events = read_page(offset)
    if raw_page == "last" and count > page_size:
        page = (count - 1) // page_size + 1
        offset = (page - 1) * page_size
        count, events = read_page(offset)
    if page > 1 and offset >= count:
        raise NotFound("Invalid page.")
    endpoints = _destinations(project, events)
    current = request.build_absolute_uri()
    previous = (
        remove_query_param(current, "page")
        if page == 2
        else replace_query_param(current, "page", page - 1)
        if page > 2
        else None
    )
    return {
        "count": count,
        "next": replace_query_param(current, "page", page + 1)
        if offset + page_size < count
        else None,
        "previous": previous,
        "results": [_event_summary(event, endpoints.get(event["endpoint"])) for event in events],
    }


def event_detail(project, event_id):
    event = _read(project, f"events/{event_id}/", event=True)
    if event.get("id") != str(event_id):
        raise GoHistoryUnavailable
    endpoint = _destinations(project, [event]).get(event["endpoint"])
    return _event_detail(event, endpoint)


def _event_detail(event, endpoint):
    if not isinstance(event.get("attempts"), list):
        raise GoHistoryUnavailable
    attempts = []
    for item in event["attempts"]:
        try:
            attempt = {key: item[key] for key in _attempt_fields}
        except KeyError, TypeError:
            raise GoHistoryUnavailable from None
        attempts.append(
            {
                **attempt,
                "due_wait_ms": item.get("due_wait_ms"),
                "request_method": "POST",
                "request_url": "",
                "request_headers": {},
                "request_body": "",
                "response_headers": {},
                "response_body": "",
                "error": safe_text(item.get("error", "")),
            }
        )
    return {
        **_event_summary(event, endpoint),
        "payload": safe_value(event.get("payload")),
        "endpoint_url": safe_url(endpoint.url) if endpoint else "",
        "attempts": attempts,
        "inbound": None,
    }


def event_export(request, project, export_type, limit):
    data = _read(project, "events/export/", {**_event_filters(request), "export_type": export_type})
    events, truncated = data.get("results"), data.get("truncated")
    if not isinstance(events, list) or len(events) > limit or type(truncated) is not bool:
        raise GoHistoryUnavailable
    endpoints = _destinations(project, events)
    format_event = _event_detail if export_type == "json" else _event_summary
    return [format_event(event, endpoints.get(event["endpoint"])) for event in events], truncated


def delivery_stats(project):
    return _project_summary(project, "stats/", ("events",))


def delivery_metrics(project, days):
    return _project_summary(
        project,
        "delivery-metrics/",
        ("window", "events", "attempts", "queue", "notes"),
        {"days": days},
    )


def _project_summary(project, path, fields, params=None):
    data = _read(project, path, params)
    if data.get("project") != str(project.id) or any(
        not isinstance(data.get(key), dict) for key in fields
    ):
        raise GoHistoryUnavailable
    return {"project": str(project.id), **{key: data[key] for key in fields}}


def destination_health(project, destination_id):
    """Project-bound snapshot; never forward arbitrary upstream fields."""
    data = _read(project, f"destinations/{destination_id}/health/")
    if data.get("project") != str(project.id) or data.get("destination") != str(destination_id):
        raise GoHistoryUnavailable
    states = {"not_observed", "closed", "degraded", "open", "half_open_ready", "probe_in_progress"}
    state = data.get("circuit_state")
    count = data.get("queued_count")
    capped = data.get("queued_count_capped")
    active = data.get("active")
    if (
        not isinstance(state, str)
        or state not in states
        or type(active) is not bool
        or type(count) is not int
        or not 0 <= count <= 10000
        or type(capped) is not bool
        or (capped and count != 10000)
    ):
        raise GoHistoryUnavailable
    result = {
        "project": str(project.id),
        "destination": str(destination_id),
        "active": active,
        "circuit_state": state,
        "queued_count": count,
        "queued_count_capped": capped,
    }
    for field, minimum, maximum in (
        ("consecutive_failures", 0, 2**31 - 1),
        ("dispatch_concurrency", 1, 8),
    ):
        value = data.get(field)
        if field not in data or (
            value is not None and (type(value) is not int or not minimum <= value <= maximum)
        ):
            raise GoHistoryUnavailable
        result[field] = value
    for field in (
        "observed_at",
        "circuit_open_until",
        "probe_until",
        "dispatch_blocked_until",
        "earliest_queue_availability_at",
    ):
        value = data.get(field)
        if field not in data or (value is None and field == "observed_at"):
            raise GoHistoryUnavailable
        if value is not None:
            try:
                stamp = parse_datetime(value) if isinstance(value, str) else None
                if stamp is None or stamp.utcoffset() is None:
                    raise ValueError
            except (ValueError, OverflowError):
                raise GoHistoryUnavailable from None
        result[field] = value
    if (count == 0) != (result["earliest_queue_availability_at"] is None):
        raise GoHistoryUnavailable
    return result
