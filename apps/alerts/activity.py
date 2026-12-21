"""Bounded, owner-visible durable notification outcomes."""
from collections import defaultdict
from datetime import UTC, timedelta

from django.db.models import Count, Q
from django.db.models.functions import TruncHour
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership

from .channels import FANOUT
from .fanout_settings import CHANNELS
from .models import AlertChannelDelivery, FailureAlertOutbox, RecoveryAlertOutbox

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


RECENT_LIMIT = 20
RECOVERY_TYPES = {
    "circuit_opened": "circuit_opened",
    "circuit_closed": "circuit_closed",
    "delivery_recovered": "delivery_recovered",
    "terminal_failure": "delivery_failed",
}


def recent_notification_rows(project_id):
    """Return latest channel outcomes without fetching outbound settings or payloads."""
    fields = ("id", "channel_kind", "status", "created_at", "sent_at")
    failures = list(FailureAlertOutbox.objects.filter(
        project_id=project_id,
    ).order_by("-created_at", "-id").values(*fields)[:RECENT_LIMIT])
    recoveries = list(RecoveryAlertOutbox.objects.filter(
        project_id=project_id, kind__in=RECOVERY_TYPES,
    ).order_by("-created_at", "-id").values(*fields, "kind")[:RECENT_LIMIT])

    # At most twenty parents per kind and one row per known channel per parent.
    # Both sets of parent IDs are derived only from the authorized project query.
    failure_ids = [row["id"] for row in failures if row["channel_kind"] == FANOUT]
    recovery_ids = [row["id"] for row in recoveries if row["channel_kind"] == FANOUT]
    attempts = defaultdict(list)
    if failure_ids or recovery_ids:
        deliveries = AlertChannelDelivery.objects.filter(
            Q(failure_id__in=failure_ids) | Q(recovery_id__in=recovery_ids),
            channel_kind__in=CHANNELS,
        ).values("id", "failure_id", "recovery_id", "channel_kind", "status", "sent_at")
        for row in deliveries:
            key = ("failure", row["failure_id"]) if row["failure_id"] else (
                "recovery", row["recovery_id"]
            )
            attempts[key].append(row)

    outcomes = []
    for kind, parents in (("failure", failures), ("recovery", recoveries)):
        for parent in parents:
            alert_type = (
                "delivery_failed" if kind == "failure" else RECOVERY_TYPES[parent["kind"]]
            )
            created = parent["created_at"]
            # A logical fan-out parent with no deliveries records suppression once,
            # not an attempt at any individual external channel.
            channel_rows = attempts[(kind, parent["id"])] or [parent]
            for row in channel_rows:
                if row["status"] not in STATUSES:
                    continue
                channel = row["channel_kind"]
                outcomes.append(((created, parent["id"], row["id"]), {
                    "id": str(row["id"]),
                    "type": alert_type,
                    "channel": channel if channel in CHANNELS else None,
                    "status": row["status"],
                    "created_at": created.isoformat(),
                    "sent_at": row["sent_at"].isoformat() if row["sent_at"] else None,
                }))
    outcomes.sort(key=lambda entry: entry[0], reverse=True)
    return [row for _, row in outcomes[:RECENT_LIMIT]]


class ProjectRecentAlertsView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        return Response(
            {"rows": recent_notification_rows(project.pk)},
            headers={"Cache-Control": "private, no-store"},
        )
