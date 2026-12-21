"""Dormant scoped consumer management views; not publicly registered yet.

The activation PR must provision the restricted management role, complete
transport-aware project publication, disclose actual capability, and audit
SAML route scope. The existing HTTP-only destination DB constraint remains.
"""

import unicodedata

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response

from apps.billing.plan_policy import polling_consumer_group_limit
from apps.billing.workspace_entitlements import effective_resource_plan, lock_workspace
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.destinations.polling_control_store import PollingControlStore
from apps.webhooks.models import Endpoint, Project

store = PollingControlStore()


def _scope(request, project_id, destination_id, *, write=False):
    project, member = get_project_membership(request.user, project_id)
    if (
        getattr(request.auth, "saml_account_id", None) is not None
        and request.auth.saml_account_id != project.account_id
    ):
        raise PermissionDenied("This project is outside the workspace session.")
    if write:
        require_role(member, AccountMembership.Role.DEVELOPER)
        # Serialize resource admissions with canonical workspace billing changes.
        # Membership/role must still hold after acquiring that lock.
        lock_workspace(project.account_id, require_active=True)
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        if (
            getattr(request.auth, "saml_account_id", None) is not None
            and request.auth.saml_account_id != project.account_id
        ):
            raise PermissionDenied("This project is outside the workspace session.")
    if project.environment != Project.Environment.PRODUCTION or not project.django_admission_epoch:
        raise NotFound("Polling destination unavailable.")
    destination = get_object_or_404(
        Endpoint, pk=destination_id, project_id=project.pk, transport=Endpoint.Transport.POLLING,
    )
    return project, destination


def _reply(value, status=200):
    return Response(value, status=status, headers={"Cache-Control": "private, no-store"})


class StrictInput(serializers.Serializer):
    def to_internal_value(self, data):
        if hasattr(data, "keys") and set(data.keys()) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": ["Unknown request fields."]})
        if hasattr(data, "getlist") and any(len(data.getlist(key)) != 1 for key in data):
            raise serializers.ValidationError({"non_field_errors": ["Duplicate request fields."]})
        return super().to_internal_value(data)


class ConsumerInput(StrictInput):
    name = serializers.CharField(max_length=120, trim_whitespace=False)

    def validate_name(self, name):
        if (
            name.strip() != name or not name
            or any(unicodedata.category(char) == "Cc" for char in name)
        ):
            raise serializers.ValidationError("Enter a valid consumer group name.")
        return name


class DeleteConsumerInput(StrictInput):
    confirmation_name = serializers.CharField(max_length=120, trim_whitespace=False)


class CredentialInput(StrictInput):
    allow_read = serializers.BooleanField(default=True)
    allow_ack = serializers.BooleanField(default=True)
    expires_days = serializers.IntegerField(min_value=1, max_value=365, default=90)

    def validate(self, attrs):
        if not attrs["allow_read"] and not attrs["allow_ack"]:
            raise serializers.ValidationError("Select read or acknowledge permission.")
        return attrs


class RotateCredentialInput(StrictInput):
    expires_days = serializers.IntegerField(min_value=1, max_value=365, default=90)


class CredentialPageInput(StrictInput):
    cursor = serializers.UUIDField(required=False)
    page_size = serializers.IntegerField(min_value=1, max_value=50, default=25)


class PollingConsumerListView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id, destination_id):
        project, destination = _scope(request, project_id, destination_id)
        return _reply(store.inventory(project.pk, destination.pk))

    @extend_schema(request=ConsumerInput, responses={201: dict})
    @transaction.atomic
    def post(self, request, project_id, destination_id):
        project, destination = _scope(request, project_id, destination_id, write=True)
        data = ConsumerInput(data=request.data)
        data.is_valid(raise_exception=True)
        limit = polling_consumer_group_limit(effective_resource_plan(project.account_id))
        consumer = store.create_group(
            project.pk, destination.pk, data.validated_data["name"], limit,
        )
        return _reply({"id": str(consumer)}, 201)


class PollingConsumerDetailView(ControlPlaneAuthenticatedView):
    @extend_schema(request=DeleteConsumerInput, responses={204: None})
    @transaction.atomic
    def delete(self, request, project_id, destination_id, consumer_id):
        project, destination = _scope(request, project_id, destination_id, write=True)
        data = DeleteConsumerInput(data=request.data)
        data.is_valid(raise_exception=True)
        if not store.delete_group(
            project.pk, destination.pk, consumer_id, data.validated_data["confirmation_name"],
        ):
            raise NotFound("Consumer unavailable or confirmation name differs.")
        return _reply(None, 204)


class PollingCredentialListView(ControlPlaneAuthenticatedView):
    @extend_schema(parameters=[CredentialPageInput], responses={200: dict})
    def get(self, request, project_id, destination_id, consumer_id):
        project, destination = _scope(request, project_id, destination_id)
        query = CredentialPageInput(data=request.query_params)
        query.is_valid(raise_exception=True)
        size = query.validated_data["page_size"]
        result = store.list_credentials(
            project.pk, destination.pk, consumer_id, query.validated_data.get("cursor"), size,
        )
        return _reply({
            "results": result[:size],
            "next_cursor": result[size - 1]["id"] if len(result) > size else None,
        })

    @extend_schema(request=CredentialInput, responses={201: dict})
    @transaction.atomic
    def post(self, request, project_id, destination_id, consumer_id):
        project, destination = _scope(request, project_id, destination_id, write=True)
        data = CredentialInput(data=request.data)
        data.is_valid(raise_exception=True)
        return _reply(
            store.issue(project.pk, destination.pk, consumer_id, **data.validated_data), 201,
        )


class PollingCredentialRotateView(ControlPlaneAuthenticatedView):
    @extend_schema(request=RotateCredentialInput, responses={201: dict})
    @transaction.atomic
    def post(self, request, project_id, destination_id, consumer_id, credential_id):
        project, destination = _scope(request, project_id, destination_id, write=True)
        data = RotateCredentialInput(data=request.data)
        data.is_valid(raise_exception=True)
        return _reply(store.rotate(
            project.pk, destination.pk, consumer_id, credential_id,
            data.validated_data["expires_days"],
        ), 201)


class PollingCredentialRevokeView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={204: None})
    @transaction.atomic
    def post(self, request, project_id, destination_id, consumer_id, credential_id):
        project, destination = _scope(request, project_id, destination_id, write=True)
        if request.data:
            raise serializers.ValidationError("This operation does not accept request fields.")
        if not store.revoke(project.pk, destination.pk, consumer_id, credential_id):
            raise NotFound("Polling credential unavailable.")
        return _reply(None, 204)
