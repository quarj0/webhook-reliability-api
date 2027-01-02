"""Authenticated read-only recovery snapshot; never probe the receiver."""

from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_datetime
from django.utils.timezone import is_aware
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.billing.workspace_entitlements import require_plan_feature
from apps.controlplane.access import get_project_membership
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.events import go_history
from apps.events.dashboard_v3_scope import revalidate_scope
from apps.webhooks.models import Endpoint, Project

_STATES = frozenset({
    "not_observed", "closed", "degraded", "open", "half_open_ready", "probe_in_progress",
})
_TIMES = (
    "observed_at", "circuit_open_until", "probe_until", "dispatch_blocked_until",
    "earliest_queue_availability_at",
)


def validate_snapshot(value, project_id, destination_id):
    try:
        if value["project"] != str(project_id) or value["destination"] != str(destination_id):
            raise ValueError
        if type(value["active"]) is not bool or value["circuit_state"] not in _STATES:
            raise ValueError
        count = value["queued_count"]
        capped = value["queued_count_capped"]
        if type(count) is not int or not 0 <= count <= 10000 or type(capped) is not bool:
            raise ValueError
        if capped and count != 10000:
            raise ValueError
        result = {
            "project": value["project"], "destination": value["destination"],
            "active": value["active"], "circuit_state": value["circuit_state"],
            "queued_count": count, "queued_count_capped": capped,
        }
        for field in _TIMES:
            raw = value[field]
            if raw is None and field != "observed_at":
                result[field] = None
                continue
            if not isinstance(raw, str) or len(raw) > 64:
                raise ValueError
            parsed = parse_datetime(raw)
            if parsed is None or not is_aware(parsed):
                raise ValueError
            result[field] = raw
        for field, lower, upper in (
            ("consecutive_failures", 0, 2**31 - 1), ("dispatch_concurrency", 1, 8),
        ):
            item = value[field]
            if item is not None and (type(item) is not int or not lower <= item <= upper):
                raise ValueError
            result[field] = item
        if (count == 0) != (result["earliest_queue_availability_at"] is None):
            raise ValueError
        return result
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise go_history.GoHistoryUnavailable from None


class DestinationHealthThrottle(UserRateThrottle):
    rate = "30/min"
    scope = "destination-recovery-health"


class DestinationRecoveryHealthView(ControlPlaneAuthenticatedView):
    throttle_classes = [DestinationHealthThrottle]

    @extend_schema(responses={200: dict, 404: dict, 503: dict})
    def get(self, request, project_id, destination_id):
        project, member = get_project_membership(request.user, project_id)
        if project.environment != Project.Environment.PRODUCTION:
            raise Http404

        def http_destination(scope):
            return get_object_or_404(
                Endpoint, pk=destination_id, project=scope, transport=Endpoint.Transport.HTTP,
            )

        endpoint = http_destination(project)
        if not go_history.uses_go_history(project):
            raise Http404
        require_plan_feature(project, "advanced_recovery")
        value = go_history._read(project, f"destinations/{endpoint.pk}/health/", event=True)
        project, _ = revalidate_scope(request, project, member)
        require_plan_feature(project, "advanced_recovery")
        endpoint = http_destination(project)
        snapshot = validate_snapshot(value, project.pk, endpoint.pk)
        # The authoritative control-plane pause takes precedence over an
        # asynchronously refreshed worker snapshot.
        snapshot["active"] = endpoint.is_active and snapshot["active"]
        return Response(snapshot, headers={"Cache-Control": "no-store"})
