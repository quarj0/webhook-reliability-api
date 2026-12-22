"""Bounded destination observations for the existing dashboard cards."""

from datetime import timedelta
from math import isfinite
from uuid import UUID

from django.db.models import Avg, Count, Min, Q
from django.http import Http404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.billing.workspace_entitlements import plan_feature_available
from apps.controlplane.access import get_project_membership
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.destinations.dispatch_observation import validate_dispatch_observation
from apps.destinations.recovery_health import _STATES
from apps.events import go_history
from apps.webhooks.models import DeliveryAttempt, Endpoint, Event, Project

_MAX_DESTINATIONS = 50
_QUEUE_LIMIT = 10000


def _legacy_observations(project, ids, recovery):
    now = timezone.now()
    cohort = Event.objects.filter(
        endpoint__project=project, endpoint_id__in=ids,
        created_at__gte=now - timedelta(hours=24), created_at__lt=now,
    )
    counts = {
        str(row["endpoint_id"]): row
        for row in cohort.values("endpoint_id").annotate(
            total=Count("id"),
            delivered=Count("id", filter=Q(status=Event.Status.DELIVERED)),
            failed=Count("id", filter=Q(status=Event.Status.FAILED)),
        )
    }
    latency = {
        str(row["event__endpoint_id"]): row["mean"]
        for row in DeliveryAttempt.objects.filter(event__in=cohort)
        .values("event__endpoint_id").annotate(mean=Avg("receiver_response_ms"))
    }
    queue = {}
    if recovery:
        queue = {
            str(row["endpoint_id"]): row
            for row in Event.objects.filter(
                endpoint__project=project, endpoint_id__in=ids,
                status__in=(Event.Status.PENDING, Event.Status.DELIVERING),
            ).values("endpoint_id").annotate(n=Count("id"), oldest=Min("created_at"))
        }
    results = []
    for pk in ids:
        key = str(pk)
        totals = counts.get(key, {})
        work = queue.get(key, {})
        count, oldest = work.get("n", 0), work.get("oldest")
        results.append({
            "destination": key,
            **{field: totals.get(field, 0) for field in ("total", "delivered", "failed")},
            "mean_receiver_response_ms": latency.get(key),
            "queued_count": min(count, _QUEUE_LIMIT) if recovery else None,
            "queued_count_capped": recovery and count > _QUEUE_LIMIT,
            "oldest_queued_age_seconds": round(max(0, (now - oldest).total_seconds()), 2)
            if oldest and count <= _QUEUE_LIMIT else None,
            # Legacy Django has no Go circuit/dispatch coordinator.
            "circuit_state": None, "dispatch_concurrency": None,
        })
    return {"project": str(project.pk), "observed_at": now.isoformat(), "results": results}


def _validate_observations(value, project, ids, recovery):
    allowed = {str(pk) for pk in ids}
    seen = set()
    results = []

    def nonnegative(value):
        return (
            type(value) in (int, float) and isfinite(value) and 0 <= value < 2**53
        )

    try:
        observed = value["observed_at"]
        timestamp = parse_datetime(observed) if isinstance(observed, str) else None
        if (
            value["project"] != str(project.pk) or not timestamp or timezone.is_naive(timestamp)
            or not isinstance(value["results"], list) or len(value["results"]) > len(allowed)
        ):
            raise ValueError
        for row in value["results"]:
            key = row["destination"]
            if key not in allowed or key in seen:
                raise ValueError
            seen.add(key)
            totals = {field: row[field] for field in ("total", "delivered", "failed")}
            if (
                any(type(n) is not int or not nonnegative(n) for n in totals.values())
                or totals["delivered"] + totals["failed"] > totals["total"]
            ):
                raise ValueError
            terminal = totals["delivered"] + totals["failed"]
            mean = row["mean_receiver_response_ms"]
            if mean is not None and not nonnegative(mean):
                raise ValueError
            result = {
                "destination": key, **totals,
                "terminal_success_rate": round(100 * totals["delivered"] / terminal, 2)
                if terminal else None,
                "mean_receiver_response_ms": mean,
                "queued_count": None, "queued_count_capped": False,
                "oldest_queued_age_seconds": None, "circuit_state": None,
                "dispatch_concurrency": None, "dispatch_policy_observation": None,
            }
            if recovery:
                count, capped = row["queued_count"], row["queued_count_capped"]
                oldest, circuit = row["oldest_queued_age_seconds"], row["circuit_state"]
                concurrency = row["dispatch_concurrency"]
                if (
                    type(count) is not int or not 0 <= count <= _QUEUE_LIMIT
                    or type(capped) is not bool or (capped and count != _QUEUE_LIMIT)
                    or (oldest is not None and not nonnegative(oldest))
                    or (count == 0 or capped) and oldest is not None
                    or (count > 0 and not capped and oldest is None)
                    or (circuit is not None and circuit not in _STATES)
                    or (concurrency is not None and (
                        type(concurrency) is not int or not 1 <= concurrency <= 8
                    ))
                ):
                    raise ValueError
                result.update(
                    queued_count=count, queued_count_capped=capped,
                    oldest_queued_age_seconds=oldest, circuit_state=circuit,
                    dispatch_concurrency=concurrency,
                    dispatch_policy_observation=validate_dispatch_observation(
                        row.get("dispatch_policy_observation"), concurrency, observed,
                    ),
                )
            results.append(result)
        return {
            "project": str(project.pk), "observed_at": observed,
            "recovery_available": recovery, "results": results,
        }
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise go_history.GoHistoryUnavailable from None


class DestinationObservationThrottle(UserRateThrottle):
    rate = "30/min"
    scope = "destination-observability"


class DestinationObservabilityView(ControlPlaneAuthenticatedView):
    throttle_classes = [DestinationObservationThrottle]

    @extend_schema(
        parameters=[OpenApiParameter("destination", UUID, many=True, required=True)],
        responses={200: dict, 404: dict, 503: dict},
    )
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        if project.environment != Project.Environment.PRODUCTION:
            raise Http404
        raw = request.query_params.getlist("destination")
        if set(request.query_params) != {"destination"} or not 1 <= len(raw) <= _MAX_DESTINATIONS:
            raise ValidationError({"destination": "Choose between 1 and 50 destination IDs."})
        try:
            ids = [UUID(item) for item in raw]
        except (TypeError, ValueError):
            raise ValidationError({"destination": "Use valid destination UUIDs."}) from None
        if len(set(ids)) != len(ids):
            raise ValidationError({"destination": "Use unique destination UUIDs."})
        if Endpoint.objects.filter(
            project=project, pk__in=ids, transport=Endpoint.Transport.HTTP,
        ).count() != len(ids):
            raise Http404
        recovery = plan_feature_available(project.account_id, "advanced_recovery")
        if go_history.uses_go_history(project):
            value = go_history._read(project, "destinations/observability/", {
                "destination": [str(pk) for pk in ids], "recovery": "1" if recovery else "0",
            })
        else:
            value = _legacy_observations(project, ids, recovery)
        return Response(
            _validate_observations(value, project, ids, recovery),
            headers={"Cache-Control": "private, no-store"},
        )
