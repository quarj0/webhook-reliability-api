"""Read-only access to Go delivery history after Django checks project membership."""

import json
import math
import re
from contextlib import suppress
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from django.conf import settings
from rest_framework.exceptions import APIException, NotFound, ValidationError
from rest_framework.utils.urls import remove_query_param, replace_query_param

from apps.controlplane.go_history_key import fleet_history_token, history_key_digest
from apps.ingress.models import IncomingSource
from apps.webhooks.log_redaction import (
    safe_headers,
    safe_payload_preview,
    safe_text,
    safe_url,
    safe_value,
)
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
    "http_class",
    "idempotency_key",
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
    return bool(getattr(project, "django_admission_epoch", None)) or (
        str(project.id) == settings.GO_DASHBOARD_PROJECT_ID.lower()
    )


def go_api_url(path, *, base_origin=None, version="v1"):
    if version not in {"v1", "v2"}:
        raise ValueError("Invalid private Go API version")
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
    return base_origin.rstrip("/") + f"/api/{version}/" + path


def project_history_token(project):
    token = settings.GO_DASHBOARD_READ_TOKEN
    if getattr(project, "django_admission_epoch", None):
        token = fleet_history_token(token, project.id)
    history_key_digest(token, project.id)
    return token


_private_v2_marker = "X-Hookstride-Private-History-V2"
_private_history_fixed_paths = frozenset({
    "events/", "events/export/", "stats/", "delivery-metrics/", "delivery-throughput/",
    "delivery-history-revision/", "delivery-security/", "destinations/observability/",
    "recovery-notices/", "inbound-source-volume/",
})
_uuid_path = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_private_history_resource = re.compile(
    rf"(?:events/{_uuid_path}/|destinations/{_uuid_path}/health/|"
    rf"inbound-sources/{_uuid_path}/state/)\Z",
)
_old_history_version = object()


def private_history_v2_url(path):
    if path not in _private_history_fixed_paths and not _private_history_resource.fullmatch(path):
        raise ValueError("Unknown private delivery history route")
    legacy_url = go_api_url(path)
    legacy_suffix = "/api/v1/" + path
    return legacy_url.removesuffix(legacy_suffix) + "/internal/v2/history/" + path



# A JSONB integer can be legal yet exceed Python's conversion limit. Likewise
# an extreme exponent must not become infinity or a fabricated zero. Keep
# the marker private to the decoder and allow it only inside display payloads.
_unsupported_history_number = object()


def _history_int(raw):
    if len(raw.lstrip("-")) > 4096:
        return _unsupported_history_number
    try:
        return int(raw)
    except ValueError:
        return _unsupported_history_number


def _history_float(raw):
    value = float(raw)
    if not math.isfinite(value) or (
        value == 0 and any(ch in "123456789" for ch in raw.lower().split("e", 1)[0])
    ):
        return _unsupported_history_number
    return value


def _invalid_history_constant(_raw):
    raise ValueError("Invalid JSON number")


def _has_unsupported_history_number(value):
    stack = [value]
    while stack:
        item = stack.pop()
        if item is _unsupported_history_number:
            return True
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def _decode_history_json(body):
    value = json.loads(
        body, parse_int=_history_int, parse_float=_history_float,
        parse_constant=_invalid_history_constant,
    )
    if not isinstance(value, dict):
        raise GoHistoryUnavailable
    rows = value.get("results")
    for row in rows if isinstance(rows, list) else [value]:
        if not isinstance(row, dict):
            continue
        if "payload" in row and _has_unsupported_history_number(row["payload"]):
            if "payload_available" in row or "payload_unavailable_reason" in row:
                raise GoHistoryUnavailable
            row.pop("payload")
            row["payload_available"] = False
            row["payload_unavailable_reason"] = "unsupported_numeric_representation"
        if "payload_preview" in row and _has_unsupported_history_number(row["payload_preview"]):
            row.pop("payload_preview")
    # Metadata and other response fields must always have their original,
    # validated type. No sentinel can escape into an API response.
    if _has_unsupported_history_number(value):
        raise GoHistoryUnavailable
    return value


def _read_history_response(url, params, headers, *, event, canonical):
    with _client.stream("GET", url, params=params, headers=headers) as response:
        if response.headers.get("X-Hookstride-Data-Plane") != "go":
            raise GoHistoryUnavailable
        marker = response.headers.get(_private_v2_marker)
        if not canonical and marker is not None:
            raise GoHistoryUnavailable
        if canonical and marker != "1":
            # Only an authentic Go 404 without the implementation marker can
            # mean an old binary. Never fallback on authorization, readiness,
            # transport failure, malformed success or an explicit v2 404.
            if response.status_code == 404 and marker is None:
                return _old_history_version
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
        return _decode_history_json(body)


def _read(project, path, params=None, *, event=False):
    try:
        token = project_history_token(project)
        headers = {"Authorization": f"Bearer {token}", "X-Hookstride-Project": str(project.id)}
        result = _read_history_response(
            private_history_v2_url(path), params, headers, event=event, canonical=True,
        )
        if result is _old_history_version:
            # Mixed-version deploy only: identical scoped GET against the
            # already-authorized private bridge, never any public v2 alias.
            return _read_history_response(
                go_api_url(path), params, headers, event=event, canonical=False,
            )
        return result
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
            "name", "url", "transport"
        )
    }


def _transport_summary(event, endpoint):
    transport = event.get("transport", "http")
    if transport not in {"http", "polling"} or (
        endpoint is not None and endpoint.transport != transport
    ):
        raise GoHistoryUnavailable
    progress = event.get("polling")
    if transport == "http":
        if progress is not None:
            raise GoHistoryUnavailable
        return {"transport": "http"} if "transport" in event else {}
    if event.get("status") in {"held_for_credits", "expired_for_credits"}:
        if progress is not None or event.get("attempt_count") != 0:
            raise GoHistoryUnavailable
        return {"transport": "polling"}
    if not isinstance(progress, dict) or set(progress) != {
        "position", "consumer_groups", "polled_groups", "acknowledged_groups", "state",
    }:
        raise GoHistoryUnavailable
    position = progress["position"]
    counts = [progress[key] for key in ("acknowledged_groups", "polled_groups", "consumer_groups")]
    if (
        not isinstance(position, str) or not position.isascii() or not position.isdecimal()
        or len(position) > 19 or not 0 < int(position) <= (2**63 - 1)
        or not all(type(value) is int and 0 <= value <= 256 for value in counts)
        or not counts[0] <= counts[1] <= counts[2]
        or event.get("status") != "pending" or event.get("attempt_count") != 0
        or event.get("delivered_at") is not None
    ):
        raise GoHistoryUnavailable
    expected = (
        "no_consumers" if not counts[2] else "acknowledged" if counts[0] == counts[2]
        else "polled" if counts[1] else "queued"
    )
    if progress["state"] != expected:
        raise GoHistoryUnavailable
    return {"transport": "polling", "polling": progress}


def _event_summary(event, endpoint):
    try:
        summary = {key: event[key] for key in _event_fields}
    except KeyError, TypeError:
        raise GoHistoryUnavailable from None
    return {
        **summary,
        **_transport_summary(event, endpoint),
        **(
            {"auto_replayed_at": event["auto_replayed_at"]}
            if event.get("auto_replayed_at")
            else {}
        ),
        **({"credit_hold_expires_at": event["credit_hold_expires_at"]}
           if event.get("credit_hold_expires_at") else {}),
        "event_type": safe_text(event["event_type"], limit=160),
        "idempotency_key": safe_text(event.get("idempotency_key") or "", limit=255),
        "last_http_status": event.get("last_http_status"),
        "last_receiver_response_ms": event.get("last_receiver_response_ms"),
        "payload_preview": (safe_payload_preview(event["payload_preview"])
                            if "payload_preview" in event and event.get("status")
                            not in {"held_for_credits", "expired_for_credits"} else None),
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
        data = _read(project, "events/", {
            **filters, "limit": page_size, "offset": start, "preview": "1",
        })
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
    return _event_detail(event, endpoint, _inbound_sources(project, [event]))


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
        status not in ("pending", "delivering", "delivered", "failed",
                       "held_for_credits", "expired_for_credits")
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


def _inbound_sources(project, events):
    ids = set()
    for event in events:
        if event.get("source_id"):
            try:
                ids.add(UUID(event["source_id"]))
            except (ValueError, TypeError, AttributeError):
                raise GoHistoryUnavailable from None
    return {
        str(source.pk): source
        for source in IncomingSource.objects.filter(project=project, pk__in=ids).only(
            "name", "provider",
        )
    }


def _event_detail(event, endpoint, inbound_sources=None):
    if not isinstance(event.get("attempts"), list) or (
        event.get("transport") == "polling" and event["attempts"]
    ):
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
                "request_headers": safe_headers(item.get("request_headers") or {}),
                "request_signing_protocol": item.get("request_signing_protocol")
                if item.get("request_signing_protocol") in ("hookstride_hmac", "standard_webhooks")
                else None,
                "observed_dns_ms": item.get("observed_dns_ms"),
                "observed_connect_ms": item.get("observed_connect_ms"),
                "observed_tls_ms": item.get("observed_tls_ms"),
                "request_body": "",
                "response_headers": safe_headers(item.get("response_headers") or {}, response=True),
                "response_body": "",
                "error": safe_text(item.get("error", "")),
            }
        )
    inbound = None
    if event.get("source_id"):
        source = (inbound_sources or {}).get(event["source_id"])
        inbound = {"source_id": event["source_id"]}
        if source:
            inbound.update(source_name=safe_text(source.name, limit=120), provider=source.provider)
        # Go acceptance keys bind the resulting deliveries to the original
        # verified receipt ID; its timing/count may not have been retained.
        key = event.get("idempotency_key") or ""
        if isinstance(key, str) and key.startswith("inbound:"):
            with suppress(ValueError):
                inbound["message_id"] = str(UUID(key.removeprefix("inbound:")))
    payload = {"payload": safe_value(event.get("payload"))}
    if "payload_available" in event or "payload_unavailable_reason" in event:
        reason = event.get("payload_unavailable_reason")
        if (
            event.get("payload_available") is not False
            or "payload" in event
            or not isinstance(reason, str)
            or reason not in {"stored_payload_budget", "unsupported_numeric_representation"}
        ):
            raise GoHistoryUnavailable
        payload = {"payload_available": False, "payload_unavailable_reason": reason}
    return {
        **_event_summary(event, endpoint),
        **payload,
        "endpoint_url": safe_url(endpoint.url) if endpoint else "",
        "attempts": attempts,
        "inbound": inbound,
    }


def event_export(request, project, export_type, limit):
    data = _read(project, "events/export/", {**_event_filters(request), "export_type": export_type})
    events, truncated = data.get("results"), data.get("truncated")
    if not isinstance(events, list) or len(events) > limit or type(truncated) is not bool:
        raise GoHistoryUnavailable
    endpoints = _destinations(project, events)
    if export_type == "json":
        sources = _inbound_sources(project, events)
        return [
            _event_detail(event, endpoints.get(event["endpoint"]), sources) for event in events
        ], truncated
    return [_event_summary(event, endpoints.get(event["endpoint"])) for event in events], truncated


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


def _project_summary(project, path, fields, params=None, *, include_trend=False):
    data = _read(project, path, params)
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
