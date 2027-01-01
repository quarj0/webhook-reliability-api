"""Canonical v2 polling destination lifecycle; no HTTP receiver or secret."""

import unicodedata

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers

from apps.billing.destination_capacity import require_destination_slot
from apps.billing.plan_policy import polling_consumer_group_limit
from apps.billing.workspace_entitlements import effective_resource_plan
from apps.destinations.polling_control_api import StrictInput
from apps.destinations.polling_control_store import PollingControlStore, PollingControlUnavailable
from apps.destinations.polling_scope import polling_scope
from apps.webhooks.models import Endpoint, Project


class PollingDestinationInput(StrictInput):
    transport = serializers.ChoiceField(choices=["polling"])
    name = serializers.CharField(max_length=120, trim_whitespace=False)

    def validate_name(self, name):
        if name.strip() != name or any(unicodedata.category(char) == "Cc" for char in name):
            raise serializers.ValidationError("Enter a valid destination name.")
        return name


class PollingDestinationUpdate(PollingDestinationInput):
    transport = serializers.ChoiceField(choices=["polling"], required=False)
    name = serializers.CharField(max_length=120, trim_whitespace=False, required=False)
    is_active = serializers.BooleanField(required=False)


def polling_destination_capability(project):
    if project.environment != Project.Environment.PRODUCTION or not project.django_admission_epoch:
        return 0
    current_plan = polling_consumer_group_limit(effective_resource_plan(project.account_id))
    if not current_plan:
        return 0
    try:
        projected = PollingControlStore.project_capability(
            project.pk, project.account_id, project.django_admission_epoch,
        )
    except PollingControlUnavailable:
        return 0
    return min(projected, current_plan)


@transaction.atomic
def create_polling_destination(request, project_id):
    project = polling_scope(request, project_id, write=True)
    data = PollingDestinationInput(data=request.data)
    data.is_valid(raise_exception=True)
    if not polling_destination_capability(project):
        raise PollingControlUnavailable
    require_destination_slot(project)
    return Endpoint.objects.create(
        project=project, name=data.validated_data["name"], transport=Endpoint.Transport.POLLING,
        url="", auto_replay_epoch=None, auto_replay_preference=False,
    )


@transaction.atomic
def update_polling_destination(request, project_id, destination_id):
    project = polling_scope(request, project_id, write=True)
    destination = get_object_or_404(
        Endpoint.objects.select_for_update(),
        pk=destination_id, project=project, transport=Endpoint.Transport.POLLING,
    )
    data = PollingDestinationUpdate(data=request.data)
    data.is_valid(raise_exception=True)
    fields = []
    if "name" in data.validated_data:
        destination.name = data.validated_data["name"]
        fields.append("name")
    if "is_active" in data.validated_data:
        active = data.validated_data["is_active"]
        if active and not destination.is_active:
            if not polling_destination_capability(project):
                raise PollingControlUnavailable
            require_destination_slot(project)
        destination.is_active = active
        fields.append("is_active")
    if fields:
        destination.save(update_fields=[*fields, "updated_at"])
    return destination
