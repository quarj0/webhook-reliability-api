"""api_keys API controllers for the Hookstride Control API."""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.api_keys.capabilities import (
    scoped_event_keys_available,
    scoped_project_keys_available,
    scoped_resource_keys_available,
)
from apps.api_keys.scopes import OWNER_ONLY_PROJECT_SCOPES, scope_catalog
from apps.billing.resource_limits import active_api_key_limit, lock_api_key_capacity
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, WorkspaceAuditEvent
from apps.controlplane.serializers import (
    APIKeyIssuedResponseSerializer,
    APIKeyIssueSerializer,
    ControlAPIKeySerializer,
)
from apps.webhooks.models import APIKey


def _require_alert_owner(request, project):
    lock_workspace(project.account_id, require_active=True)
    _, membership = get_project_membership(request.user, project.pk)
    require_role(membership, AccountMembership.Role.OWNER)


class ProjectAPIKeyScopeCatalogView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=dict)
    def get(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        resources = scoped_resource_keys_available(project)
        project_scopes = resources or scoped_project_keys_available(project)
        events = project_scopes or scoped_event_keys_available(project)
        return Response(
            scope_catalog(
                scoped_events_available=events,
                scoped_project_available=project_scopes,
                scoped_resources_available=resources,
                owner=membership.role == AccountMembership.Role.OWNER,
            ),
            headers={"Cache-Control": "private, no-store"},
        )


class KeyCreationThrottle(UserRateThrottle):
    scope = "project_key_creation"
    rate = "30/min"

    def get_cache_key(self, request, view):
        return super().get_cache_key(request, view) if request.method == "POST" else None


class ProjectAPIKeyListCreateView(ControlPlaneAuthenticatedView):
    throttle_classes = [*ControlPlaneAuthenticatedView.throttle_classes, KeyCreationThrottle]

    @extend_schema(responses=ControlAPIKeySerializer(many=True))
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        api_keys = APIKey.objects.filter(project=project).order_by("-created_at")
        response = Response(ControlAPIKeySerializer(api_keys, many=True).data)
        response["Cache-Control"] = "private, no-store"
        response["X-Hookstride-API-Key-Edit"] = "1"
        limit = active_api_key_limit(project)
        if limit is not None:
            response["X-Hookstride-Active-Api-Key-Limit"] = str(limit)
        return response

    @extend_schema(
        request=APIKeyIssueSerializer, responses={201: APIKeyIssuedResponseSerializer}
    )
    @transaction.atomic
    def post(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        serializer = APIKeyIssueSerializer(data=request.data, context={"project": project})
        serializer.is_valid(raise_exception=True)

        if OWNER_ONLY_PROJECT_SCOPES.intersection(serializer.validated_data.get("scopes") or []):
            _require_alert_owner(request, project)

        expires_days = serializer.validated_data.get(
            "expires_days",
            settings.CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS,
        )
        api_key, raw_key = APIKey.issue(
            project=project,
            name=serializer.validated_data["name"],
            expires_at=timezone.now() + timedelta(days=expires_days) if expires_days > 0 else None,
            scopes=serializer.validated_data.get("scopes"),
        )

        _audit_key(project=project, actor=request.user, api_key=api_key, action="api_key.created")
        return Response(
            {
                "api_key": ControlAPIKeySerializer(api_key).data,
                "key": raw_key,
            },
            status=status.HTTP_201_CREATED,
            headers={"Cache-Control": "private, no-store"},
        )


class APIKeyUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120, required=False, allow_blank=False)
    expires_days = serializers.IntegerField(required=False, min_value=1, max_value=3650)

    def validate(self, attrs):
        if (
            not isinstance(self.initial_data, dict)
            or set(self.initial_data) - {"name", "expires_days"}
        ):
            raise serializers.ValidationError("Only name and expiration may be edited.")
        if not attrs:
            raise serializers.ValidationError("Specify a name or a new lifetime.")
        return attrs


class ProjectAPIKeyRevokeView(ControlPlaneAuthenticatedView):
    @extend_schema(request=APIKeyUpdateSerializer, responses=ControlAPIKeySerializer)
    def patch(self, request, project_id, key_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        serializer = APIKeyUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            lock_api_key_capacity(project)
            api_key = get_object_or_404(
                APIKey.objects.select_for_update(), pk=key_id, project=project,
            )
            if not api_key.is_usable():
                return Response(
                    {"detail": "Cannot edit an expired or revoked key."},
                    status=status.HTTP_409_CONFLICT,
                )
            if OWNER_ONLY_PROJECT_SCOPES.intersection(api_key.scopes or []):
                _require_alert_owner(request, project)
            changes = serializer.validated_data
            fields = []
            if "name" in changes:
                api_key.name = changes["name"]
                fields.append("name")
            if "expires_days" in changes:
                api_key.expires_at = timezone.now() + timedelta(days=changes["expires_days"])
                fields.append("expires_at")
            api_key.save(update_fields=fields)
            _audit_key(
                project=project, actor=request.user, api_key=api_key, action="api_key.updated",
            )
        return Response(
            ControlAPIKeySerializer(api_key).data,
            headers={"Cache-Control": "private, no-store"},
        )

    @extend_schema(request=None, responses={204: None})
    def delete(self, request, project_id, key_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        api_key = get_object_or_404(APIKey, id=key_id, project=project)
        api_key.revoke()
        return Response(status=status.HTTP_204_NO_CONTENT)


class RotationSerializer(serializers.Serializer):
    expires_days = serializers.IntegerField(required=False, min_value=1, max_value=3650)

    def validate(self, attrs):
        if not isinstance(self.initial_data, dict) or set(self.initial_data) - {"expires_days"}:
            raise serializers.ValidationError("Rotation cannot change API key permissions.")
        return attrs


def _audit_key(*, project, actor, api_key, action):
    WorkspaceAuditEvent.objects.create(
        account=project.account,
        actor=actor,
        action=action,
        subject=str(api_key.pk),
        metadata={
            "project_id": str(project.pk),
            "name": api_key.name,
            "masked_key": api_key.masked_key,
            "scopes": api_key.scopes,
        },
    )


class ProjectAPIKeyRotateView(ControlPlaneAuthenticatedView):
    @extend_schema(
        request=RotationSerializer, responses={201: APIKeyIssuedResponseSerializer}
    )
    def post(self, request, project_id, key_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        serializer = RotationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            lock_api_key_capacity(project)
            old = get_object_or_404(
                APIKey.objects.select_for_update(),
                pk=key_id,
                project=project,
            )
            if not old.is_usable():
                return Response(
                    {"detail": "Cannot rotate an expired or revoked key."},
                    status=status.HTTP_409_CONFLICT,
                )
            if OWNER_ONLY_PROJECT_SCOPES.intersection(old.scopes or []):
                _require_alert_owner(request, project)
            days = serializer.validated_data.get("expires_days")
            new, raw = APIKey.issue(
                project=project, name=old.name, replacing=old,
                expires_at=timezone.now() + timedelta(days=days) if days else old.expires_at,
                scopes=old.scopes,
            )
            _audit_key(
                project=project,
                actor=request.user,
                api_key=old,
                action="api_key.rotated",
            )
            _audit_key(
                project=project,
                actor=request.user,
                api_key=new,
                action="api_key.created",
            )
        return Response(
            {"api_key": ControlAPIKeySerializer(new).data, "key": raw},
            status=status.HTTP_201_CREATED,
            headers={"Cache-Control": "private, no-store"},
        )


class ProjectAPIKeyDeleteView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={204: None})
    def post(self, request, project_id, key_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        with transaction.atomic():
            api_key = get_object_or_404(
                APIKey.objects.select_for_update(), pk=key_id, project=project
            )
            _audit_key(
                project=project,
                actor=request.user,
                api_key=api_key,
                action="api_key.deleted",
            )
            api_key.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
