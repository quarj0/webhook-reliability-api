"""Bounded, owner-visible aggregation of durable notification outcomes."""
from datetime import UTC, timedelta

from django.db.models import Count
from django.db.models.functions import TruncHour
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership

from .models import FailureAlertOutbox, RecoveryAlertOutbox

STATUSES = tuple(FailureAlertOutbox.Status.values)


def notification_activity(project_id):
    end = (
        timezone.now().astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        + timedelta(hours=1)
    )
    start = end - timedelta(hours=24)
    totals = {status: 0 for status in STATUSES}
    buckets = {
        start + timedelta(hours=i): {status: 0 for status in STATUSES}
        for i in range(24)
    }
    kinds = {}
    for name, model in (("failure", FailureAlertOutbox), ("recovery", RecoveryAlertOutbox)):
        kinds[name] = {status: 0 for status in STATUSES}
        for row in model.objects.filter(
            project_id=project_id, created_at__gte=start, created_at__lt=end,
        ).annotate(hour=TruncHour("created_at", tzinfo=UTC)).values(
            "hour", "status",
        ).annotate(total=Count("pk")).order_by():
            status, hour, count = row["status"], row["hour"], row["total"]
            if status in totals and hour in buckets:
                totals[status] += count
                kinds[name][status] += count
                buckets[hour][status] += count
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "totals": totals,
        "by_kind": kinds,
        "hours": [
            {"start": hour.isoformat(), "counts": counts} for hour, counts in buckets.items()
        ],
    }


class ProjectNotificationActivityView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        return Response(
            notification_activity(project.pk), headers={"Cache-Control": "private, no-store"},
        )
