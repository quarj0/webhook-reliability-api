"""Scoped retained HTTP analytics on the exact commissioned Team legacy plan."""

import json
from datetime import timedelta
from uuid import UUID

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.workspace_entitlements import active_paid_subscriptions
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import ProjectSubscriptionSecurityEpoch
from apps.events import go_history
from apps.events.dashboard_v3_scope import current_scope, revalidate_scope
from apps.events.local_analytics import local_analytics

WINDOWS = {
    "1h": (600, 6),
    "24h": (14400, 6),
    "7d": (86400, 7),
    **{f"{d}d": (14400 * d, 6) for d in range(8, 361)},
}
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
                    row["upper_ms"] is None if upper is None else
                    type(row["upper_ms"]) is int and row["upper_ms"] == upper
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



def team_basis(project):
    now = timezone.now()
    rows = list(active_paid_subscriptions(project.account_id, now=now).filter(
        plan_code="team", current_period_end__gt=now,
    ).values_list("pk", "current_period_end", "provider"))
    if not rows:
        raise PermissionDenied({
            "detail": "Advanced analytics requires Team.",
            "code": "PLAN_FEATURE_REQUIRED", "feature": "advanced_analytics",
        })
    ids = [row[0] for row in rows]
    epochs = dict(ProjectSubscriptionSecurityEpoch.objects.filter(
        subscription_id__in=ids,
    ).values_list("subscription_id", "epoch"))
    if set(epochs) != set(ids) or any(not epoch or not epoch.int for epoch in epochs.values()):
        raise go_history.GoHistoryUnavailable
    return tuple((identifier, end, provider, epochs[identifier])
                 for identifier, end, provider in rows)


class ProjectAdvancedAnalyticsView(ControlPlaneAuthenticatedView):
    @extend_schema(parameters=[OpenApiParameter("window", str, enum=list(WINDOWS))],
                   responses=OpenApiTypes.OBJECT)
    def get(self, request, project_id):
        project, member = current_scope(request, project_id)
        original = team_basis(project)
        retention = settings.WEBHOOK_TEAM_LOG_RETENTION_DAYS
        if type(retention) is not int or not 1 <= retention <= 366:
            raise go_history.GoHistoryUnavailable
        window = request.query_params.get("window", "7d")
        if (set(request.query_params) - {"window"}
                or len(request.query_params.getlist("window")) > 1 or window not in WINDOWS):
            raise ValidationError({"window": "Choose 1h, 24h or 7–360 days."})
        if window.endswith("d") and int(window[:-1]) > retention:
            raise PermissionDenied("Range exceeds retained history.")
        uses_go = go_history.uses_go_history(project)
        if project.django_admission_epoch:
            raw = go_history.advanced_analytics(project, window)
        elif uses_go:
            # A pilot without commissioned authority cannot use this report.
            raise go_history.GoHistoryUnavailable
        else:
            seconds, buckets = WINDOWS[window]
            raw = local_analytics(project, window, retention, seconds=seconds, buckets=buckets)
        data = validate_snapshot(raw, project, window)
        current, _ = revalidate_scope(request, project, member)
        if (go_history.uses_go_history(current) != uses_go or team_basis(current) != original
                or data["coverage"]["retention_days"] != retention):
            raise go_history.GoHistoryUnavailable
        if (len(json.dumps(data, separators=(",", ":")).encode())
                > go_history.ANALYTICS_MAX_RESPONSE_BYTES):
            raise go_history.GoHistoryUnavailable
        return Response(data, headers={"Cache-Control": "private, no-store"})
