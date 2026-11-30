"""Bounded, owner-visible aggregation of durable notification outcomes."""
from datetime import UTC, timedelta

from django.db.models import Case, CharField, Count, Value, When
from django.db.models.functions import TruncHour
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership

from .models import FailureAlertOutbox, RecoveryAlertOutbox

STATUSES = tuple(FailureAlertOutbox.Status.values)
CHANNELS = ("email", "slack", "webhook", "unknown")


HISTORY_LIMIT = 25


def recent_notifications(project_id, start, end):
    """Read at most 26 rows per outbox; return only allowlisted metadata."""
    items = []
    for kind, model in (("failure", FailureAlertOutbox), ("recovery", RecoveryAlertOutbox)):
        rows = model.objects.filter(
            project_id=project_id, created_at__gte=start, created_at__lt=end,
            status__in=STATUSES,
        ).order_by("-created_at", "-pk").values(
            "pk", "created_at", "channel_kind", "status", "attempts", "sent_at",
        )[:HISTORY_LIMIT + 1]
        for row in rows:
            items.append({
                "id": str(row["pk"]),
                "kind": kind,
                "channel": row["channel_kind"] if row["channel_kind"] in CHANNELS else "unknown",
                "status": row["status"],
                "attempts": row["attempts"],
                "created_at": row["created_at"].isoformat(),
                "sent_at": row["sent_at"].isoformat() if row["sent_at"] else None,
            })
    items.sort(key=lambda row: (row["created_at"], row["id"]), reverse=True)
    return {"items": items[:HISTORY_LIMIT], "has_more": len(items) > HISTORY_LIMIT}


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
    channels = {kind: {status: 0 for status in STATUSES} for kind in CHANNELS}
    for name, model in (("failure", FailureAlertOutbox), ("recovery", RecoveryAlertOutbox)):
        kinds[name] = {status: 0 for status in STATUSES}
        for row in model.objects.filter(
            project_id=project_id, created_at__gte=start, created_at__lt=end,
        ).annotate(
            hour=TruncHour("created_at", tzinfo=UTC),
            activity_channel=Case(
                *(When(channel_kind=kind, then=Value(kind)) for kind in CHANNELS[:-1]),
                default=Value("unknown"), output_field=CharField(),
            ),
        ).values(
            "hour", "status", "activity_channel",
        ).annotate(total=Count("pk")).order_by():
            status, hour, count = row["status"], row["hour"], row["total"]
            if status in totals and hour in buckets:
                totals[status] += count
                kinds[name][status] += count
                channels[row["activity_channel"]][status] += count
                buckets[hour][status] += count
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "totals": totals,
        "by_kind": kinds,
        "by_channel": channels,
        "recent": recent_notifications(project_id, start, end),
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
