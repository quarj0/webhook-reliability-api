"""Read-only access to Go delivery history after Django checks project membership."""

import json
import re
from contextlib import suppress
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID

import anyio
import httpx
from asgiref.sync import async_to_sync
from django.conf import settings
from rest_framework.exceptions import APIException, NotFound, ValidationError
from rest_framework.utils.urls import remove_query_param, replace_query_param

from apps.controlplane.go_history_key import fleet_history_token, history_key_digest
from apps.webhooks.log_redaction import safe_text, safe_url, safe_value
from apps.webhooks.models import Endpoint

_client = httpx.Client(timeout=3.0, follow_redirects=False, trust_env=False)
ANALYTICS_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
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
    "idempotency_key",
    "q",
    "from_date",
    "to_date",
)


class GoHistoryUnavailable(APIException):
    status_code = 503
    default_detail = "Delivery history is temporarily unavailable."


class AnalyticsWindowTooLarge(APIException):
    status_code = 503
    default_detail = {
        "code": "ANALYTICS_WINDOW_TOO_LARGE", "detail": "Choose a shorter analytics window.",
    }


class GoHistoryReadOnly(APIException):
    status_code = 409
    default_detail = (
        "This delivery history is read-only. Event changes are unavailable for this project."
    )


def uses_go_history(project):
    return bool(getattr(project, "django_admission_epoch", None)) or (
        str(project.id) == settings.GO_DASHBOARD_PROJECT_ID.lower()
    )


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


def project_history_token(project):
    token = settings.GO_DASHBOARD_READ_TOKEN
    if getattr(project, "django_admission_epoch", None):
        token = fleet_history_token(token, project.id)
    history_key_digest(token, project.id)
    return token


def _read(project, path, params=None, *, event=False):
    try:
        token = project_history_token(project)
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




def private_history_v2_url(path):
    if path not in {
        "events/dead-letter/", "delivery-metrics/", "advanced-analytics/",
        "workspace-allowance/", "delivery-security/",
        "delivery-throughput/", "delivery-history-revision/", "destinations/observability/",
    } and not re.fullmatch(
        r"inbound-sources/[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}/state/", path,
    ):
        raise ValueError("Unknown private dashboard read route")
    legacy = go_api_url(path)
    return legacy.removesuffix("/api/v1/" + path) + "/internal/v2/history/" + path


async def _bounded_private_response(url, params, headers, *, timeout, cap, analytics=False):
    # One cancellation scope covers DNS, connect, headers, every body chunk
    # and stream cleanup. A peer cannot extend it by trickling bytes.
    with anyio.fail_after(timeout):
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, trust_env=False,
        ) as client:
            async with client.stream(
                "GET", url, params=params, headers={**headers, "Accept-Encoding": "identity"},
            ) as response:
                if (response.headers.get_list("X-Hookstride-Data-Plane") != ["go"]
                        or response.headers.get_list("X-Hookstride-Private-History-V2") != ["1"]
                        or response.headers.get_list("Content-Encoding") not in ([], ["identity"])):
                    raise GoHistoryUnavailable
                status = response.status_code
                if status == 400:
                    raise ValidationError("Invalid dashboard read filters.")
                if status != 200 and not (analytics and status == 503):
                    raise GoHistoryUnavailable
                body = bytearray()
                limit = cap if status == 200 else 1024
                async for chunk in response.aiter_raw():
                    if len(body) + len(chunk) > limit:
                        raise GoHistoryUnavailable
                    body.extend(chunk)
                return status, bytes(body)


def bounded_private_json(project, path, params, *, timeout, cap, analytics=False):
    try:
        token = project_history_token(project)
        deadline = monotonic() + timeout
        status, body = async_to_sync(_bounded_private_response)(
            private_history_v2_url(path), params,
            {"Authorization": f"Bearer {token}", "X-Hookstride-Project": str(project.pk)},
            timeout=timeout, cap=cap, analytics=analytics,
        )
        value = json.loads(body)
        if monotonic() > deadline or not isinstance(value, dict):
            raise GoHistoryUnavailable
        if status == 503:
            if value == {
                "code": "ANALYTICS_WINDOW_TOO_LARGE",
                "detail": "Choose a shorter analytics window.",
            }:
                raise AnalyticsWindowTooLarge
            raise GoHistoryUnavailable
        return value
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, RecursionError):
        raise GoHistoryUnavailable from None


def _read_v3(project, path, params, *, analytics=False):
    """Canonical scope and singleton probe markers, no legacy/public fallback."""
    return bounded_private_json(
        project, path, params, timeout=20 if analytics else 3,
        cap=_max_response_bytes, analytics=analytics,
    )


def dead_letter_page(request, project, page_size):
    """Server-complete actionable queue; never approximate from history pages."""
    if set(request.query_params) - {"queue", "page", "page_size"}:
        raise ValidationError("The actionable queue accepts only pagination.")
    if any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
        raise ValidationError("The actionable queue accepts only one value per filter.")
    raw_page = request.query_params.get("page") or "1"
    try:
        page = 1 if raw_page == "last" else int(raw_page)
        offset = (page - 1) * page_size
        if not 1 <= page_size <= 100 or page < 1 or offset > 1_000_000:
            raise ValueError
    except (TypeError, ValueError):
        raise NotFound("Invalid page.") from None

    def read_page(start):
        data = _read_v3(project, "events/dead-letter/", {"limit": page_size, "offset": start})
        count, events = data.get("count"), data.get("results")
        if (data.get("queue") != "dead-letter" or type(count) is not int or count < 0
                or not isinstance(events, list)
                or len(events) != min(page_size, max(0, count-start))
                or any(not isinstance(event, dict) or event.get("status") != "failed"
                       or event.get("transport") != "http" for event in events)):
            raise GoHistoryUnavailable
        try:
            ids = [str(UUID(event["id"])) for event in events]
        except (ValueError, TypeError, KeyError, AttributeError):
            raise GoHistoryUnavailable from None
        if len(set(ids)) != len(ids):
            raise GoHistoryUnavailable
        return count, events

    count, events = read_page(offset)
    if raw_page == "last" and count > page_size:
        page = (count - 1) // page_size + 1
        offset = (page - 1) * page_size
        if offset > 1_000_000:
            raise NotFound("Invalid page.")
        count, events = read_page(offset)
    if page > 1 and offset >= count:
        raise NotFound("Invalid page.")
    endpoints = _destinations(project, events)
    rows = []
    for event in events:
        endpoint = endpoints.get(event["endpoint"])
        if endpoint is not None and endpoint.transport != Endpoint.Transport.HTTP:
            raise GoHistoryUnavailable
        summary = _event_summary(event, endpoint)
        code = event.get("last_http_status")
        summary["last_http_status"] = code if type(code) is int and 100 <= code <= 599 else None
        summary["transport"] = "http"
        rows.append(summary)
    current = request.build_absolute_uri()
    return {
        "queue": "dead-letter", "count": count,
        "next": replace_query_param(current, "page", page+1)
            if offset+page_size < count else None,
        "previous": (remove_query_param(current, "page") if page == 2 else
                     replace_query_param(current, "page", page-1) if page > 2 else None),
        "results": rows,
    }


def advanced_analytics(project, window):
    return _read_v3(project, "advanced-analytics/", {"window": window}, analytics=True)


def delivery_metrics_v3(project, days):
    result = _project_summary(
        project, "delivery-metrics/", ("window", "events", "attempts", "queue", "notes"),
        {"days": days}, include_trend=True, reader=_read_v3,
    )
    if ("trend" not in result or any(
            type(result["queue"].get(key)) is not int or result["queue"][key] < 0
            for key in ("retrying", "failed"))):
        raise GoHistoryUnavailable
    return result


def delivery_security_observation(project, handoff):
    """A newer attestation must use the exact private v2 marker; no legacy fallback."""
    try:
        token = project_history_token(project)
        suffix = "/api/v1/delivery-security/"
        legacy = go_api_url("delivery-security/")
        if not legacy.endswith(suffix):
            raise GoHistoryUnavailable
        url = legacy.removesuffix(suffix) + "/internal/v2/history/delivery-security/"
        deadline = monotonic() + 3
        with _client.stream(
            "GET", url, params={"handoff": handoff},
            headers={
                "Authorization": f"Bearer {token}",
                "X-Hookstride-Project": str(project.pk),
            },
        ) as response:
            if (response.status_code != 200
                    or response.headers.get_list("X-Hookstride-Data-Plane") != ["go"]
                    or response.headers.get_list("X-Hookstride-Private-History-V2") != ["1"]):
                raise GoHistoryUnavailable
            body = bytearray()
            for chunk in response.iter_bytes():
                if len(body) + len(chunk) > 4096 or monotonic() > deadline:
                    raise GoHistoryUnavailable
                body.extend(chunk)
            value = json.loads(body)
            if not isinstance(value, dict) or monotonic() > deadline:
                raise GoHistoryUnavailable
            return value
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError):
        raise GoHistoryUnavailable from None


def _destinations(project, events):
    try:
        ids = [UUID(event["endpoint"]) for event in events]
    except AttributeError, KeyError, TypeError, ValueError:
        raise GoHistoryUnavailable from None
    return {
        str(endpoint.id): endpoint
        for endpoint in Endpoint.objects.filter(project_id=project.id, id__in=ids).only(
            "name", "url", "transport"
        )
    }


def _event_summary(event, endpoint):
    try:
        summary = {key: event[key] for key in _event_fields}
    except KeyError, TypeError:
        raise GoHistoryUnavailable from None
    return {
        **summary,
        **(
            {"auto_replayed_at": event["auto_replayed_at"]}
            if event.get("auto_replayed_at")
            else {}
        ),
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
            trimmed = search.strip()
            normalized = str(UUID(trimmed))
            if trimmed.lower() != normalized:
                filters["q"] = normalized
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


def support_delivery_evidence(project, event_id=None):
    """Return only allowlisted evidence to Support; do not relay the Go response."""
    from apps.support.diagnostics import classify_delivery_attempt

    if event_id is None:
        page = _read(project, "events/", {"limit": 1, "offset": 0})
        events = page.get("results")
        if not isinstance(events, list) or len(events) > 1:
            raise GoHistoryUnavailable
        if not events:
            return {"recent_event": None}
        try:
            event_id = UUID(events[0]["id"])
        except (KeyError, TypeError, ValueError, AttributeError):
            raise GoHistoryUnavailable from None

    try:
        event = _read(project, f"events/{event_id}/", event=True)
    except NotFound:
        return {"recent_event": None}
    if event.get("id") != str(event_id):
        raise GoHistoryUnavailable
    status = event.get("status")
    count = event.get("attempt_count")
    attempts = event.get("attempts")
    if (
        status not in ("pending", "delivering", "delivered", "failed")
        or type(count) is not int or not 0 <= count <= 100000
        or not isinstance(attempts, list)
        or any(
            not isinstance(item, dict) or type(item.get("attempt_number")) is not int
            for item in attempts
        )
    ):
        raise GoHistoryUnavailable
    evidence = {"recent_event": {"status": status, "attempts": count}}
    if attempts:
        last = max(attempts, key=lambda item: item["attempt_number"])
        code = last.get("status_code")
        code = code if type(code) is int and 100 <= code <= 599 else None
        err = last.get("error")
        evidence["last_attempt"] = {
            "http_status": code,
            "reason": classify_delivery_attempt(code, err if isinstance(err, str) else ""),
        }
    return evidence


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
        include_trend=True,
    )


def _project_summary(project, path, fields, params=None, *, include_trend=False, reader=None):
    data = (reader or _read)(project, path, params)
    if data.get("project") != str(project.id) or any(
        not isinstance(data.get(key), dict) for key in fields
    ):
        raise GoHistoryUnavailable
    summary = {"project": str(project.id), **{key: data[key] for key in fields}}
    if not include_trend or not isinstance(trend := data.get("trend"), dict):
        return summary
    interval = trend.get("interval")
    buckets = trend.get("buckets")
    expected_interval = "hour" if params["days"] == "1" else "day"
    bucket_fields = ("total", "delivered", "failed", "pending")
    if (
        interval != expected_interval
        or not isinstance(buckets, list)
        or not 1 <= len(buckets) <= 31
    ):
        return summary
    for bucket in buckets:
        if (
            not isinstance(bucket, dict)
            or not isinstance(bucket.get("start"), str)
            or len(bucket["start"]) > 32
            or any(
                not isinstance(bucket.get(key), int)
                or isinstance(bucket[key], bool)
                or bucket[key] < 0
                for key in bucket_fields
            )
        ):
            return summary
    summary["trend"] = {
        "interval": interval,
        "buckets": [
            {"start": bucket["start"], **{key: bucket[key] for key in bucket_fields}}
            for bucket in buckets
        ],
    }
    return summary
