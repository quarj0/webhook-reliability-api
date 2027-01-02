"""Dashboard throughput: retained delivery cohort, not a billing counter."""

from datetime import timedelta

from django.conf import settings
from django.db.models import Count, Q
from django.http import Http404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing import workspace_entitlements
from apps.controlplane.access import get_project_membership
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.events import go_history
from apps.events.dashboard_v3_scope import revalidate_scope
from apps.webhooks.models import Event, Project

# Match the existing dashboard's Testing chart exactly.
WINDOWS = {
    "1h": (600, 6),
    "24h": (14400, 6),
    "7d": (86400, 7),
    **{f"{d}d": (14400 * d, 6) for d in range(8, 361)},
}
STATUSES = ("delivered", "retried", "failed")


def retained_throughput(project, window):
    seconds, size = WINDOWS[window]
    step = timedelta(seconds=seconds)
    end = timezone.now()
    start = end - step * size
    events = Event.objects.filter(
        endpoint__project=project,
        endpoint__is_active=True,
        endpoint__transport="http",
        created_at__gte=start,
        created_at__lt=end,
    )
    outcomes = {
        "delivered": Q(status=Event.Status.DELIVERED),
        "retried": Q(
            status__in=(Event.Status.PENDING, Event.Status.DELIVERING),
            attempt_count__gt=0,
        ),
        "failed": Q(status=Event.Status.FAILED),
    }
    counters = {}
    for index in range(size):
        time_filter = Q(
            created_at__gte=start + step * index,
            created_at__lt=start + step * (index + 1),
        )
        for name, condition in outcomes.items():
            counters[f"{name}_{index}"] = Count("pk", filter=time_filter & condition)
    counts = events.aggregate(**counters)
    return {
        "project": str(project.pk),
        "window": window,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "buckets": [
            {
                "start": (start + step * index).isoformat(),
                **{name: counts[f"{name}_{index}"] for name in STATUSES},
            }
            for index in range(size)
        ],
    }


def validate_throughput(data, project, window):
    seconds, size = WINDOWS[window]
    step = timedelta(seconds=seconds)

    def timestamp(value):
        if not isinstance(value, str) or len(value) > 64:
            raise ValueError
        value = parse_datetime(value)
        if value is None or timezone.is_naive(value):
            raise ValueError
        return value

    try:
        if data["project"] != str(project.pk) or data["window"] != window:
            raise ValueError
        start, end = timestamp(data["start"]), timestamp(data["end"])
        if end - start != step * size:
            raise ValueError
        buckets = data["buckets"]
        if not isinstance(buckets, list) or len(buckets) != size:
            raise ValueError
        rows = []
        for index, bucket in enumerate(buckets):
            if timestamp(bucket["start"]) != start + step * index:
                raise ValueError
            counts = {name: bucket[name] for name in STATUSES}
            if any(type(value) is not int or not 0 <= value < 2**53 for value in counts.values()):
                raise ValueError
            rows.append({"start": bucket["start"], **counts})
        return {
            "project": str(project.pk),
            "window": window,
            "start": data["start"],
            "end": data["end"],
            "buckets": rows,
        }
    except KeyError, TypeError, ValueError, OverflowError:
        raise go_history.GoHistoryUnavailable from None


class ProjectDeliveryThroughputView(ControlPlaneAuthenticatedView):
    @extend_schema(
        parameters=[
            OpenApiParameter(
                "window",
                str,
                enum=list(WINDOWS),
                description="Retained delivery cohort on active destinations (default 24h).",
            ),
        ],
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        if project.environment != Project.Environment.PRODUCTION:
            raise Http404
        params = request.query_params
        window = params.get("window", "24h")
        if set(params) - {"window"} or len(params.getlist("window")) > 1 or window not in WINDOWS:
            raise ValidationError(
                {"window": "Choose 1h, 24h or 7–360 days within your retention period."}
            )

        def permitted():
            if not window.endswith("d"):
                return True
            days = {
                "free": settings.WEBHOOK_FREE_LOG_RETENTION_DAYS,
                "flex": settings.WEBHOOK_EVENT_RETENTION_DAYS,
                "team": settings.WEBHOOK_TEAM_LOG_RETENTION_DAYS,
            }.get(workspace_entitlements.effective_resource_plan(project.account_id), 0)
            return int(window[:-1]) <= days

        if not permitted():
            raise PermissionDenied(
                {"code": "PLAN_FEATURE_REQUIRED", "detail": "Range exceeds retained history."}
            )
        if go_history.uses_go_history(project):
            data = go_history._read_v3(project, "delivery-throughput/", {"window": window})
        else:
            data = retained_throughput(project, window)
        project, _ = revalidate_scope(request, project, membership)
        if not permitted():
            raise PermissionDenied(
                {"code": "PLAN_FEATURE_REQUIRED", "detail": "Range exceeds retained history."}
            )
        return Response(
            validate_throughput(data, project, window),
            headers={"Cache-Control": "private, no-store"},
        )
