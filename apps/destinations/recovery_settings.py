"""Project-scoped configuration and verified execution readback."""

from collections.abc import Mapping

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.plan_policy import (
    AUTO_REPLAY_ON_RECOVERY,
    AUTO_REPLAY_WINDOW_HOURS,
    TESTING_AUTO_REPLAY_WINDOW_HOURS,
    auto_replay_plan_limits,
)
from apps.billing.workspace_entitlements import effective_resource_plan, lock_workspace
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.destinations.auto_replay import (
    AUTO_REPLAY_PLANS,
    configured_auto_replay,
    eligible_for_auto_replay,
    replay_policy_identity,
    runtime_replay_receipt,
    validate_auto_replay_configuration,
)
from apps.webhooks.models import Endpoint, Project


class RecoveryPreference(serializers.Serializer):
    enabled = serializers.BooleanField()
    destination_id = serializers.UUIDField(required=False)
    trigger = serializers.CharField(required=False)
    max_replays_per_event = serializers.IntegerField(required=False, min_value=1, max_value=10)

    def to_internal_value(self, data):
        if not isinstance(data, Mapping) or set(data) - set(self.fields):
            raise serializers.ValidationError({
                "non_field_errors": "Unexpected automatic replay configuration field.",
            })
        if "max_replays_per_event" in data and type(data["max_replays_per_event"]) is not int:
            raise serializers.ValidationError({
                "max_replays_per_event": "Automatic replay cap must be an integer.",
            })
        return super().to_internal_value(data)

    def validate(self, data):
        configurable = "trigger" in data or "max_replays_per_event" in data
        if configurable and not (
            data["enabled"] and "destination_id" in data
            and {"trigger", "max_replays_per_event"} <= set(data)
        ):
            raise serializers.ValidationError(
                "Changing trigger or cap requires both fields and an enabled destination."
            )
        return data


def snapshot(project):
    plan = effective_resource_plan(project.account_id)
    limits = auto_replay_plan_limits(plan)
    included = plan in AUTO_REPLAY_PLANS
    receipt = runtime_replay_receipt(project, plan)
    configurable = receipt is not None
    available = included and (configurable or eligible_for_auto_replay(project))
    destinations = []
    for endpoint in Endpoint.objects.filter(project=project).select_related(
        "delivery_contract"
    ).order_by("name", "pk"):
        config = configured_auto_replay(endpoint, plan)
        effective = bool(
            available and endpoint.is_active and endpoint.transport == "http"
            and config and (
                receipt.policies.get(str(endpoint.pk)) == replay_policy_identity(endpoint)
                if receipt else
                config.trigger == AUTO_REPLAY_ON_RECOVERY and config.max_replays_per_event == 1
            )
        )
        destinations.append({
            "id": str(endpoint.pk),
            "name": endpoint.name,
            "active": endpoint.is_active,
            "enabled": endpoint.auto_replay_enabled,
            "effective": effective,
            "trigger": endpoint.auto_replay_trigger,
            "max_replays_per_event": endpoint.auto_replay_max_replays,
        })
    return {
        "included": included,
        "available": available,
        "default_enabled": included,
        "window_hours": (
            AUTO_REPLAY_WINDOW_HOURS
            if project.environment == Project.Environment.PRODUCTION
            else TESTING_AUTO_REPLAY_WINDOW_HOURS
        ),
        # Retain the legacy global fields for previous dashboard versions.
        "max_replays_per_event": 1,
        "trigger": AUTO_REPLAY_ON_RECOVERY,
        "eligible_failure": "receiver_http_5xx",
        "configurable": configurable,
        "plan_max_replays_per_event": limits.max_replays_per_event,
        "available_triggers": list(limits.triggers) if configurable else [],
        "destinations": destinations,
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
        lock_workspace(project.account_id, require_active=True)
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        if project.environment != Project.Environment.PRODUCTION:
            raise PermissionDenied("Live automatic replay is only available in Production.")
        plan = effective_resource_plan(project.account_id)
        enabled = form.validated_data["enabled"]
        if enabled and plan not in AUTO_REPLAY_PLANS:
            raise PermissionDenied("Automatic replay preferences require Flex or Team.")
        config_update = "trigger" in form.validated_data
        if config_update and runtime_replay_receipt(project, plan) is None:
            raise PermissionDenied("This project has no verified configurable replay runtime.")
        destinations = Endpoint.objects.select_for_update().filter(
            project=project, transport="http",
        )
        target = form.validated_data.get("destination_id")
        if target is not None:
            destinations = destinations.filter(pk=target)
        rows = list(destinations.order_by("pk"))
        if target is not None and not rows:
            raise ValidationError("Destination not found in this project.")
        for endpoint in rows:
            if enabled:
                try:
                    config = validate_auto_replay_configuration(
                        plan,
                        form.validated_data.get("trigger", endpoint.auto_replay_trigger),
                        form.validated_data.get(
                            "max_replays_per_event", endpoint.auto_replay_max_replays,
                        ),
                    )
                except DjangoValidationError as exc:
                    raise ValidationError(exc.message_dict if hasattr(exc, "message_dict")
                                          else exc.messages) from None
                if (
                    endpoint.auto_replay_trigger != config.trigger
                    or endpoint.auto_replay_max_replays != config.max_replays_per_event
                ):
                    endpoint.auto_replay_trigger = config.trigger
                    endpoint.auto_replay_max_replays = config.max_replays_per_event
                    endpoint.rotate_auto_replay_epoch()
            endpoint.auto_replay_enabled = enabled
            endpoint.save(update_fields=[
                "auto_replay_trigger", "auto_replay_max_replays", "auto_replay_preference",
                "auto_replay_epoch", "updated_at",
            ])
        return Response(snapshot(project), headers={"Cache-Control": "private, no-store"})
