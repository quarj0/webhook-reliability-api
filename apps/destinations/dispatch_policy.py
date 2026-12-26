"""Versioned customer delivery policy: strictly bounded and secret-free."""

from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.destinations.models import DestinationDispatchPolicy
from apps.webhooks.models import Endpoint, Project

INHERITED = {"version": 1, "concurrency": None, "rate": None}
CAPABILITIES = {
    "max_concurrency": 8,
    "period_seconds": [1, 60],
    "max_requests_per_second": 1000,
    "max_burst": 8,
}


def parse_dispatch_policy(value):
    """Reject coercion, unknown fields and impossible rates at both boundaries."""
    if (
        not isinstance(value, dict)
        or set(value) != {"version", "concurrency", "rate"}
        or type(value["version"]) is not int
        or value["version"] != 1
    ):
        raise serializers.ValidationError("A version 1 dispatch policy is required.")
    concurrency = value["concurrency"]
    if concurrency is not None and (
        not isinstance(concurrency, dict)
        or set(concurrency) != {"mode", "max"}
        or concurrency["mode"] not in ("fixed", "adaptive")
        or type(concurrency["max"]) is not int
        or not 1 <= concurrency["max"] <= 8
    ):
        raise serializers.ValidationError(
            {"concurrency": "Choose fixed or adaptive, with a maximum of 1–8."}
        )
    rate = value["rate"]
    if rate is not None and (
        not isinstance(rate, dict)
        or set(rate) != {"requests", "period_seconds", "burst"}
        or any(type(rate[k]) is not int for k in rate)
        or rate["period_seconds"] not in (1, 60)
        or not 1 <= rate["requests"] <= 1000 * rate["period_seconds"]
        or not 1 <= rate["burst"] <= min(8, rate["requests"])
    ):
        raise serializers.ValidationError(
            {"rate": "Choose a bounded rate per second or minute and burst 1–8."}
        )
    return value


def _policy_target(request, project_id, destination_id, *, lock=False):
    if lock:
        # Same scope/token revocation snapshot as other real delivery controls.
        from apps.events.go_dashboard_replay import locked_replay_project

        project = locked_replay_project(request, project_id)
    else:
        project, _ = get_project_membership(request.user, project_id)
    if project.environment != Project.Environment.PRODUCTION or not project.django_admission_epoch:
        raise Http404
    endpoints = Endpoint.objects.select_for_update() if lock else Endpoint.objects.all()
    return get_object_or_404(
        endpoints, pk=destination_id, project=project, transport=Endpoint.Transport.HTTP
    )


def _etag(endpoint, revision):
    return f'"dispatch-{endpoint.pk}-{revision}"'


def _receipt(endpoint, row, status):
    revision = row.revision if row else 0
    projected = bool(
        row
        and endpoint.is_active
        and row.applied_handoff == endpoint.project.django_admission_epoch
        and row.applied_until is not None
        and row.applied_until > timezone.now()
    )
    state = (
        "paused"
        if not endpoint.is_active
        else "inherited"
        if row is None
        else "projected"
        if projected and row.applied_revision == revision
        else "pending"
    )
    return Response(
        {
            "destination": str(endpoint.pk),
            "desired": row.desired if row else INHERITED,
            "revision": revision,
            "capabilities": CAPABILITIES,
            "effective": row.applied_policy if projected else None,
            "applied_revision": row.applied_revision if projected else None,
            "sync_state": state,
        },
        status=status,
        headers={"ETag": _etag(endpoint, revision), "Cache-Control": "private, no-store"},
    )


class DestinationDispatchPolicyView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict, 404: dict})
    def get(self, request, project_id, destination_id):
        endpoint = _policy_target(request, project_id, destination_id)
        row = DestinationDispatchPolicy.objects.filter(endpoint=endpoint).first()
        return _receipt(endpoint, row, 200)

    @extend_schema(
        request=dict, responses={200: dict, 202: dict, 400: dict, 403: dict, 412: dict, 428: dict}
    )
    @transaction.atomic
    def put(self, request, project_id, destination_id):
        endpoint = _policy_target(request, project_id, destination_id, lock=True)
        observed = request.headers.get("If-Match")
        if not observed:
            return Response(
                {"detail": "Read the current dispatch policy before replacing it."}, status=428
            )
        desired = parse_dispatch_policy(request.data)
        row = DestinationDispatchPolicy.objects.filter(endpoint=endpoint).first()
        if observed != _etag(endpoint, row.revision if row else 0):
            return Response(
                {"detail": "Dispatch policy changed; reload and try again."}, status=412
            )
        if desired == (row.desired if row else INHERITED):
            return _receipt(endpoint, row, 200)
        row, _ = DestinationDispatchPolicy.objects.update_or_create(
            endpoint=endpoint,
            defaults={"revision": row.revision + 1 if row else 1, "desired": desired},
        )
        return _receipt(endpoint, row, 202)
