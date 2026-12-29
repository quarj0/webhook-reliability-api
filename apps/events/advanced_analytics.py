"""Bounded retained HTTP analytics; never a billing or polling counter."""

import json
from datetime import timedelta
from pathlib import Path
from threading import BoundedSemaphore
from uuid import UUID

from django.db import DatabaseError, connection, transaction
from django.http import Http404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.enterprise_contracts import active_enterprise_contract
from apps.billing.workspace_entitlements import effective_resource_plan, history_days
from apps.controlplane.access import get_project_membership
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.events import go_history
from apps.events.throughput import WINDOWS
from apps.webhooks.models import Project

CORE = (Path(__file__).resolve().parents[2] / "dataplane/advanced_analytics_core.sql").read_text()
LOCAL = """
WITH scope AS MATERIALIZED (
 SELECT p.id AS project_id,%s::int AS retention_days,statement_timestamp() AS end_at
 FROM public.webhooks_project p JOIN public.webhooks_account a ON a.id=p.account_id
 WHERE p.id=%s::uuid AND p.is_active AND a.is_active AND p.environment='production'
), bounds AS MATERIALIZED (
 SELECT *,%s::text AS window,end_at-make_interval(secs=>%s::int) AS requested_start,
 greatest(end_at-make_interval(secs=>%s::int),
     end_at-make_interval(secs=>retention_days*86400)) AS current_start,
 CASE WHEN make_interval(secs=>%s::int*2)<=make_interval(secs=>retention_days*86400)
      THEN end_at-make_interval(secs=>%s::int*2) END AS previous_start,
 make_interval(secs=>%s::int) AS step FROM scope
), candidate_events AS MATERIALIZED (
 SELECT e.id,e.endpoint_id AS destination_id,s.id AS source_id,e.status,e.created_at,e.delivered_at
 FROM bounds b JOIN public.webhooks_endpoint d ON d.project_id=b.project_id AND d.transport='http'
 JOIN public.webhooks_event e ON e.endpoint_id=d.id
 LEFT JOIN public.ingress_incomingdelivery i ON i.event_id=e.id
 LEFT JOIN public.ingress_incomingmessage m ON m.id=i.message_id
 LEFT JOIN public.ingress_incomingsource s ON s.id=m.source_id AND s.project_id=b.project_id
 WHERE e.created_at>=coalesce(b.previous_start,b.current_start) AND e.created_at<b.end_at
  AND e.status NOT IN ('held_for_credits','expired_for_credits')
 ORDER BY e.created_at DESC,e.id DESC LIMIT 550001
), candidate_attempts AS MATERIALIZED (
 SELECT a.event_id,a.attempt_number,a.created_at AS finished_at,a.status_code AS http_status,
 coalesce(a.status_code BETWEEN 200 AND 299,false) AS successful,
 a.duration_ms AS dispatch_ms,a.receiver_response_ms AS receiver_ms,
 CASE WHEN a.status_code BETWEEN 200 AND 299 THEN NULL
      WHEN a.status_code BETWEEN 300 AND 399 THEN 'http_3xx'
      WHEN a.status_code BETWEEN 400 AND 499 THEN 'http_4xx'
      WHEN a.status_code BETWEEN 500 AND 599 THEN 'http_5xx'
      ELSE 'transport_or_unknown' END AS failure_kind
 FROM candidate_events e JOIN public.webhooks_deliveryattempt a ON a.event_id=e.id
 CROSS JOIN bounds b WHERE a.created_at>=e.created_at AND a.created_at<b.end_at
 AND (SELECT count(*) FROM candidate_events)<=550000 LIMIT 2000001
)
"""
_local_budget = BoundedSemaphore(1)
HISTOGRAM_BOUNDS = (0, 10, 25, 50, 100, 250, 500, 1000, 5000, 30000, None)
FAILURES = {
    "http_3xx",
    "http_4xx",
    "http_5xx",
    "destination_concurrency",
    "circuit_open",
    "network_policy",
    "proxy_unavailable",
    "proxy_tunnel_unconfirmed",
    "destination_config_unavailable",
    "invalid_payload_contract",
    "transport_or_unknown",
}


def require(condition):
    if not condition:
        raise ValueError("Invalid advanced analytics receipt")


def integer(n):
    require(type(n) is int and 0 <= n < 2**53)
    return n


def timestamp(value):
    require(isinstance(value, str) and len(value) <= 64)
    parsed = parse_datetime(value)
    require(parsed is not None and timezone.is_aware(parsed))
    return parsed


def metrics(value):
    import math

    require(
        type(value) is dict
        and set(value)
        == {
            "events",
            "attempts",
            "latency",
            "http_status",
            "failures",
        }
    )
    e, a = value["events"], value["attempts"]
    require(
        type(e) is dict
        and set(e) == {"accepted", "delivered", "failed", "pending", "recovered_after_retry"}
    )
    require(type(a) is dict and set(a) == {"total", "retried", "with_http_status"})
    for n in (*e.values(), *a.values()):
        integer(n)
    require(e["accepted"] == e["delivered"] + e["failed"] + e["pending"])
    require(e["recovered_after_retry"] <= e["delivered"])
    require(a["retried"] <= a["total"] and a["with_http_status"] <= a["total"])
    latency = value["latency"]
    require(
        type(latency) is dict and set(latency) == {"end_to_end_ms", "dispatch_ms", "receiver_ms"}
    )
    for key, dist in latency.items():
        fields = {"samples", "p50", "p95", "p99"}
        require(type(dist) is dict and set(dist) in (fields, fields | {"histogram"}))
        samples = integer(dist["samples"])
        require(samples <= (e["delivered"] if key == "end_to_end_ms" else a["total"]))
        values = [dist[k] for k in ("p50", "p95", "p99")]
        if not samples:
            require(values == [None, None, None])
        else:
            require(all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values))
            require(values == sorted(values))
        # Earlier Go receipts omit histogram. Never manufacture buckets from
        # percentiles; only relay exact, complete, ordered observations.
        if "histogram" in dist:
            histogram = dist["histogram"]
            require(type(histogram) is list and len(histogram) == len(HISTOGRAM_BOUNDS) - 1)
            counts = []
            for index, row in enumerate(histogram):
                require(type(row) is dict and set(row) == {"lower_ms", "upper_ms", "count"})
                lower, upper = HISTOGRAM_BOUNDS[index:index + 2]
                require(type(row["lower_ms"]) is int and row["lower_ms"] == lower)
                require(
                    (row["upper_ms"] is None if upper is None else
                     type(row["upper_ms"]) is int and row["upper_ms"] == upper)
                )
                counts.append(integer(row["count"]))
            require(sum(counts) == samples)
            if samples:
                for percentile, observed in zip((50, 95, 99), values, strict=True):
                    rank = (samples * percentile + 99) // 100
                    cumulative = 0
                    for index, count in enumerate(counts):
                        cumulative += count
                        if cumulative >= rank:
                            lower, upper = HISTOGRAM_BOUNDS[index:index + 2]
                            require(lower <= observed and (upper is None or observed < upper))
                            break
    for key, field, allowed, max_size in (
        ("http_status", "status", set(range(100, 600)), 500),
        ("failures", "kind", FAILURES, len(FAILURES)),
    ):
        rows = value[key]
        require(type(rows) is list and len(rows) <= max_size)
        seen = set()
        count = 0
        for row in rows:
            require(type(row) is dict and set(row) == {field, "count"})
            identifier = row[field]
            require(type(identifier) is (int if field == "status" else str))
            require(identifier in allowed and identifier not in seen)
            seen.add(identifier)
            count += integer(row["count"])
        require(count == a["with_http_status"] if key == "http_status" else count <= a["total"])
    return value


def validate_snapshot(data, project, window):
    """Reject unknown fields or inconsistent private data rather than relay raw JSON."""
    try:
        require(
            type(data) is dict
            and set(data)
            == {
                "project",
                "environment",
                "window",
                "captured_at",
                "current",
                "previous",
                "destinations",
                "sources",
                "retry_trend",
                "coverage",
            }
        )
        require(
            data["project"] == str(project.pk)
            and data["environment"] == "production"
            and data["window"] == window
        )
        end = timestamp(data["captured_at"])
        require(-5 <= (timezone.now() - end).total_seconds() <= 30)
        seconds, size = WINDOWS[window]

        def period(row):
            require(type(row) is dict)
            start, finish = timestamp(row["start"]), timestamp(row["end"])
            require(start < finish)
            metrics({k: v for k, v in row.items() if k not in {"start", "end"}})
            return start, finish

        start, finish = period(data["current"])
        require(finish == end and 0 < (end - start).total_seconds() <= seconds * size)
        coverage = data["coverage"]
        require(
            type(coverage) is dict
            and set(coverage)
            == {
                "retention_days",
                "current_complete_by_retention",
                "previous_complete_by_retention",
                "requested_start",
                "source_unattributed_events",
                "destination_groups",
                "source_groups",
                "resource_limit",
            }
        )
        require(
            1 <= integer(coverage["retention_days"]) <= 366 and coverage["resource_limit"] == 100
        )
        requested = timestamp(coverage["requested_start"])
        require((end - requested).total_seconds() == seconds * size)
        cutoff = end - timedelta(days=coverage["retention_days"])
        require(start == max(requested, cutoff))
        require(
            (data["previous"] is not None)
            == (requested - timedelta(seconds=seconds * size) >= cutoff)
        )
        require(coverage["current_complete_by_retention"] is (start == requested))
        require(coverage["previous_complete_by_retention"] is (data["previous"] is not None))
        require(
            integer(coverage["source_unattributed_events"]) <= data["current"]["events"]["accepted"]
        )
        if data["previous"] is not None:
            prior_start, prior_end = period(data["previous"])
            require(
                prior_end == requested
                and (prior_end - prior_start).total_seconds() == seconds * size
            )
        for key, group_count in (
            ("destinations", "destination_groups"),
            ("sources", "source_groups"),
        ):
            rows = data[key]
            require(type(rows) is list and len(rows) == min(integer(coverage[group_count]), 100))
            seen = set()
            accepted = 0
            for row in rows:
                require(
                    type(row) is dict
                    and type(row["id"]) is str
                    and str(UUID(row["id"])) == row["id"]
                )
                require(row["id"] not in seen)
                seen.add(row["id"])
                metrics({k: v for k, v in row.items() if k != "id"})
                accepted += row["events"]["accepted"]
            expected = data["current"]["events"]["accepted"]
            if key == "sources":
                expected -= coverage["source_unattributed_events"]
            require(accepted <= expected)
            if coverage[group_count] <= 100:
                require(accepted == expected)
        trend = data["retry_trend"]
        require(type(trend) is list and 0 < len(trend) <= size)
        for i, row in enumerate(trend):
            require(type(row) is dict and set(row) == {"start", "attempts", "retries"})
            require((timestamp(row["start"]) - start).total_seconds() == i * seconds)
            require(integer(row["retries"]) <= integer(row["attempts"]))
        require(sum(row["attempts"] for row in trend) == data["current"]["attempts"]["total"])
        require(sum(row["retries"] for row in trend) == data["current"]["attempts"]["retried"])
        periods = [data["current"]] + ([data["previous"]] if data["previous"] is not None else [])
        require(sum(p["events"]["accepted"] for p in periods) <= 550000)
        require(sum(p["attempts"]["total"] for p in periods) <= 2000000)
        return data
    except KeyError, TypeError, ValueError, OverflowError, AttributeError:
        raise go_history.GoHistoryUnavailable from None


def authorize(user, project_id):
    project, _ = get_project_membership(user, project_id)
    if project.environment != Project.Environment.PRODUCTION:
        raise Http404
    plan = effective_resource_plan(project.account_id)
    custom = active_enterprise_contract(project.account_id) is not None
    if plan != "team" and not custom:
        raise PermissionDenied(
            {
                "detail": "Advanced analytics requires Team or an approved Custom agreement.",
                "code": "PLAN_FEATURE_REQUIRED",
                "feature": "advanced_analytics",
            }
        )
    retention = history_days(project.account_id, plan)
    return project, retention


def local_snapshot(project, window, retention):
    if connection.vendor != "postgresql":
        raise go_history.GoHistoryUnavailable
    seconds, count = WINDOWS[window]
    duration = seconds * count
    if not _local_budget.acquire(blocking=False):
        raise go_history.GoHistoryUnavailable
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '15000ms'")
            cursor.execute("SET LOCAL work_mem = '16MB'")
            cursor.execute("SET LOCAL TimeZone = 'UTC'")
            cursor.execute(
                LOCAL + CORE,
                (retention, project.pk, window, duration, duration, duration, duration, seconds),
            )
            row = cursor.fetchone()
            if row is None or row[1] is not False:
                raise go_history.GoHistoryUnavailable
            if row[0] is None:
                raise go_history.AnalyticsWindowTooLarge
            raw = row[0] if isinstance(row[0], str) else json.dumps(row[0])
            if len(raw.encode("utf-8")) > go_history.ANALYTICS_MAX_RESPONSE_BYTES:
                raise go_history.GoHistoryUnavailable
            return json.loads(raw)
    except DatabaseError:
        raise go_history.GoHistoryUnavailable from None
    finally:
        _local_budget.release()


class ProjectAdvancedAnalyticsView(ControlPlaneAuthenticatedView):
    @extend_schema(
        parameters=[
            OpenApiParameter(
                "window", str, enum=list(WINDOWS), description="Retained HTTP event cohort."
            )
        ],
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request, project_id):
        project, retention = authorize(request.user, project_id)
        params = request.query_params
        window = params.get("window", "7d")
        if set(params) - {"window"} or len(params.getlist("window")) > 1 or window not in WINDOWS:
            raise ValidationError({"window": "Choose 1h, 24h or 7–360 days."})
        if window.endswith("d") and int(window[:-1]) > retention:
            raise PermissionDenied("Range exceeds retained history.")
        uses_go = go_history.uses_go_history(project)
        epoch = project.django_admission_epoch
        if uses_go:
            data = go_history.advanced_analytics(project, window)
        else:
            data = local_snapshot(project, window, retention)
        data = validate_snapshot(data, project, window)
        # A paid entitlement/tenant revocation during a slow read must not
        # turn the completed query into newly authorized data.
        # Repeat the original bearer authentication (including expiry, active
        # user, MFA and the exact SAML binding/revision) from fresh DB rows.
        fresh = ControlPlaneTokenAuthentication().authenticate(request)
        if fresh is None or fresh[0].pk != request.user.pk or fresh[1].pk != request.auth.pk:
            raise AuthenticationFailed("Invalid or expired control-plane token.")
        current_project, current_retention = authorize(fresh[0], project_id)
        if (
            current_project.account_id != project.account_id
            or current_project.django_admission_epoch != epoch
            or go_history.uses_go_history(current_project) != uses_go
            or current_retention != retention
        ):
            raise go_history.GoHistoryUnavailable
        # Compact canonical JSON is also bounded at the outward API boundary;
        # never return a truncated aggregate or arbitrary upstream additions.
        if (
            len(json.dumps(data, separators=(",", ":")).encode("utf-8"))
            > go_history.ANALYTICS_MAX_RESPONSE_BYTES
        ):
            raise go_history.GoHistoryUnavailable
        return Response(data, headers={"Cache-Control": "private, no-store"})
