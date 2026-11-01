"""api_keys API controllers for the Hookstride Control API."""

from datetime import timedelta

from django.conf import settings
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.controlplane.serializers import (
    APIKeyIssuedResponseSerializer,
    APIKeyIssueSerializer,
    ControlAPIKeySerializer,
)
from apps.webhooks.models import APIKey


class ProjectAPIKeyListCreateView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=ControlAPIKeySerializer(many=True))
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        api_keys = APIKey.objects.filter(project=project).order_by("-created_at")
        return Response(ControlAPIKeySerializer(api_keys, many=True).data)

    @extend_schema(request=APIKeyIssueSerializer, responses={201: APIKeyIssuedResponseSerializer})
    def post(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        serializer = APIKeyIssueSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        api_key, raw_key = APIKey.issue(
            project=project,
            name=serializer.validated_data["name"],
        )
        expires_days = serializer.validated_data.get(
            "expires_days",
            settings.CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS,
        )
        if expires_days > 0:
            api_key.expires_at = timezone.now() + timedelta(days=expires_days)
            api_key.save(update_fields=["expires_at"])

        return Response(
            {
                "api_key": ControlAPIKeySerializer(api_key).data,
                "key": raw_key,
            },
            status=status.HTTP_201_CREATED,
        )


class ProjectAPIKeyRevokeView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={204: None})
    def delete(self, request, project_id, key_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        api_key = get_object_or_404(APIKey, id=key_id, project=project)
        api_key.revoke()
        return Response(status=status.HTTP_204_NO_CONTENT)
