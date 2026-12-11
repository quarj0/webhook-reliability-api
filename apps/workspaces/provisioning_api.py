"""Create an independent Free workspace from an authenticated dashboard."""

import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken, WorkspaceAuditEvent
from apps.projects.creation import create_project
from apps.projects.initial_key import issue_initial_key, wants_initial_key
from apps.webhooks.models import Account

User = get_user_model()
CREATED = "workspace.created_self_service"
CREATIONS_PER_30_DAYS = 4


class WorkspaceCreateInput(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    request_id = serializers.UUIDField()

    def validate_name(self, value):
        if not value.isprintable():
            raise serializers.ValidationError("Use a printable workspace name.")
        return value


def _result(account_id, project_id, code, initial_key=None):
    payload = {"account_id": str(account_id), "project_id": str(project_id)}
    if initial_key:
        payload["initial_api_key"] = initial_key
    return Response(
        payload,
        status=code,
        headers={"Cache-Control": "private, no-store"},
    )


class WorkspaceCreateView(ControlPlaneAuthenticatedView):
    @extend_schema(request=WorkspaceCreateInput,
                   responses={200: OpenApiTypes.OBJECT, 201: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        form = WorkspaceCreateInput(data=request.data)
        form.is_valid(raise_exception=True)
        name = form.validated_data["name"]
        request_id = str(form.validated_data["request_id"])

        # Serialize both quota checks and same-key retries. Account erasure takes
        # the same user lock before freezing workspace ownership and sessions.
        user = User.objects.select_for_update().filter(pk=request.user.pk, is_active=True).first()
        if not user or not ControlToken.objects.filter(
            pk=getattr(request.auth, "pk", None), user=user,
            name="Dashboard session", is_active=True,
            revoked_at__isnull=True, expires_at__gt=timezone.now(),
        ).exists():
            raise PermissionDenied("Sign in to the dashboard before creating a workspace.")

        created = WorkspaceAuditEvent.objects.filter(actor=user, action=CREATED)
        prior = created.filter(subject=request_id).select_related("account").first()
        if prior:
            if not prior.account.is_active or not AccountMembership.objects.filter(
                user=user, account=prior.account, role=AccountMembership.Role.OWNER, is_active=True,
            ).exists() or not prior.account.projects.filter(
                pk=prior.metadata.get("project_id"), is_active=True,
            ).exists():
                return Response(
                    {"detail": "That request no longer has an accessible workspace and project."},
                    status=status.HTTP_409_CONFLICT,
                )
            if prior.metadata.get("name") != name:
                raise ValidationError({"name": "This request was already used with another name."})
            return _result(prior.account_id, prior.metadata["project_id"], status.HTTP_200_OK)

        if AccountMembership.objects.filter(
            user=user, role=AccountMembership.Role.OWNER, is_active=True, account__is_active=True,
        ).exists():
            raise PermissionDenied({
                "detail": "You already own a workspace. Delete it before creating another.",
                "code": "WORKSPACE_LIMIT",
            })
        recent = created.filter(created_at__gte=timezone.now() - timedelta(days=30))
        if recent.count() >= CREATIONS_PER_30_DAYS:
            raise PermissionDenied({
                "detail": "You’ve reached the workspace creation limit for the past 30 days.",
                "code": "WORKSPACE_CREATION_LIMIT",
            })

        slug = slugify(name)[:45] or "workspace"
        account = Account.objects.create(name=name, slug=f"{slug}-{uuid.uuid4().hex}")
        AccountMembership.objects.create(
            account=account, user=user, role=AccountMembership.Role.OWNER,
        )
        project = create_project(account_id=account.pk, name="Default", slug="default")
        WorkspaceAuditEvent.objects.create(
            account=account, actor=user, action=CREATED, subject=request_id,
            metadata={"name": name, "project_id": str(project.pk)},
        )
        initial_key = issue_initial_key(project) if wants_initial_key(request) else None
        return _result(account.pk, project.pk, status.HTTP_201_CREATED, initial_key)
