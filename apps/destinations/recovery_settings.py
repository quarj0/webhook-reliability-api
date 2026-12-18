"""Configure saved recovery preferences without granting delivery authority."""
from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.plan_policy import (
    AUTO_REPLAY_WINDOW_HOURS,
    TESTING_AUTO_REPLAY_WINDOW_HOURS,
)
from apps.billing.workspace_entitlements import effective_resource_plan, lock_workspace
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.destinations.auto_replay import AUTO_REPLAY_PLANS, eligible_for_auto_replay
from apps.webhooks.models import Endpoint, Project


class RecoveryPreference(serializers.Serializer):
    enabled = serializers.BooleanField()
    destination_id = serializers.UUIDField(required=False)


def snapshot(project):
    included = effective_resource_plan(project.account_id) in AUTO_REPLAY_PLANS
    available = included and eligible_for_auto_replay(project)
    return {
        "included": included,
        "available": available,
        "default_enabled": included,
        "window_hours": (
            AUTO_REPLAY_WINDOW_HOURS
            if project.environment == Project.Environment.PRODUCTION
            else TESTING_AUTO_REPLAY_WINDOW_HOURS
        ),
        "max_replays_per_event": 1,
        "trigger": "successful_delivery",
        "eligible_failure": "receiver_http_5xx",
        "destinations": [
            {
                "id": str(endpoint.pk),
                "name": endpoint.name,
                "active": endpoint.is_active,
                "enabled": endpoint.auto_replay_enabled,
                "effective": available and endpoint.is_active and endpoint.auto_replay_enabled,
            }
            for endpoint in Endpoint.objects.filter(project=project).order_by("name", "pk")
        ],
    }


class ProjectRecoverySettingsView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        return Response(snapshot(project), headers={"Cache-Control": "private, no-store"})

    @extend_schema(request=RecoveryPreference, responses={200: dict})
    @transaction.atomic
    def patch(self, request, project_id):
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        form = RecoveryPreference(data=request.data)
        form.is_valid(raise_exception=True)
        lock_workspace(project.account_id)
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        if effective_resource_plan(project.account_id) not in AUTO_REPLAY_PLANS:
            raise PermissionDenied("Automatic replay preferences require Flex or Team.")
        destinations = Endpoint.objects.select_for_update().filter(project=project)
        target = form.validated_data.get("destination_id")
        if target is not None:
            destinations = destinations.filter(pk=target)
        rows = list(destinations.order_by("pk"))
        if target is not None and not rows:
            raise ValidationError("Destination not found in this project.")
        for endpoint in rows:
            endpoint.auto_replay_enabled = form.validated_data["enabled"]
            endpoint.save(update_fields=[
                "auto_replay_preference", "auto_replay_epoch", "updated_at",
            ])
        return Response(snapshot(project), headers={"Cache-Control": "private, no-store"})
