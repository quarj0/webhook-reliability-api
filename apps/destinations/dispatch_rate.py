"""Versioned per-receiver dispatch settings for commissioned production projects."""

from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, lock_project_control_actor
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.destinations.pacing import destination_pacing_available
from apps.events.dashboard_v3_scope import revalidate_scope
from apps.webhooks.models import Endpoint


def _scope(request, project_id):
    project, member = get_project_membership(request.user, project_id)
    if not destination_pacing_available(project):
        raise Http404
    return project, member


def _snapshot(project, endpoint):
    return Response(
        {
            "project": str(project.pk),
            "destination": str(endpoint.pk),
            "requests_per_second": endpoint.dispatch_rps,
            "revision": endpoint.updated_at.isoformat(),
            "pending": not project.data_plane_synced_at
            or project.data_plane_synced_at < endpoint.updated_at,
        },
        headers={"Cache-Control": "private, no-store"},
    )


class DestinationRateUpdateSerializer(serializers.Serializer):
    revision = serializers.CharField()
    requests_per_second = serializers.IntegerField(min_value=1, max_value=200, allow_null=True)


class DestinationRateSnapshotSerializer(DestinationRateUpdateSerializer):
    project = serializers.UUIDField()
    destination = serializers.UUIDField()
    pending = serializers.BooleanField()


class DestinationRateView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=DestinationRateSnapshotSerializer)
    def get(self, request, project_id, destination_id):
        project, member = _scope(request, project_id)
        endpoint = get_object_or_404(
            Endpoint,
            project=project,
            pk=destination_id,
            transport=Endpoint.Transport.HTTP,
        )
        project, _ = revalidate_scope(request, project, member)
        return _snapshot(project, endpoint)

    @extend_schema(
        request=DestinationRateUpdateSerializer, responses=DestinationRateSnapshotSerializer
    )
    @transaction.atomic
    def post(self, request, project_id, destination_id):
        project, _ = _scope(request, project_id)
        project = lock_project_control_actor(request, project)
        endpoint = get_object_or_404(
            Endpoint.objects.select_for_update(),
            project=project,
            pk=destination_id,
            transport=Endpoint.Transport.HTTP,
            is_active=True,
        )
        data = request.data
        if not isinstance(data, dict) or set(data) != {"requests_per_second", "revision"}:
            raise ValidationError("Supply a dispatch rate and the current revision.")
        rate = data["requests_per_second"]
        if rate is not None and (type(rate) is not int or not 1 <= rate <= 200):
            raise ValidationError("Use 1–200 requests per second or null to remove the cap.")
        if data["revision"] != endpoint.updated_at.isoformat():
            return Response({"detail": "Refresh destination settings before saving."}, status=409)
        if endpoint.dispatch_rps != rate:
            endpoint.dispatch_rps = rate
            endpoint.save(update_fields=["dispatch_rps", "updated_at"])
        return _snapshot(project, endpoint)
