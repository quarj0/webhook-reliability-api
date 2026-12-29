"""Isolated Testing projects with persistent synthetic outcomes."""

import io

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import (
    AuthenticationFailed,
    NotFound,
    ParseError,
    PermissionDenied,
    ValidationError,
)
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from apps.billing.workspace_entitlements import workspace_project_allowance
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken
from apps.ingress.models import TestingWorkspaceProject, TestingWorkspaceSimulation
from apps.ingress.testing_workspace_limits import MAX_READ_PAGE, MAX_RETAINED_PER_PROJECT, RETENTION
from apps.webhooks.models import Account

Role = AccountMembership.Role
MANAGERS = frozenset((Role.OWNER, Role.ADMIN))
SIMULATORS = MANAGERS | {Role.DEVELOPER}


class _StrictInput(serializers.Serializer):
    def to_internal_value(self, data):
        if hasattr(data, "getlist") and any(len(data.getlist(key)) != 1 for key in data):
            raise ValidationError("Ambiguous Testing input.")
        if hasattr(data, "keys") and set(data) - set(self.fields):
            raise ValidationError({"non_field_errors": ["Unsupported fields."]})
        return super().to_internal_value(data)


class ProjectInput(_StrictInput):
    name = serializers.CharField(max_length=100, trim_whitespace=True)

    def validate_name(self, value):
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValidationError("Invalid project name.")
        return value


class SimulationInput(_StrictInput):
    request_id = serializers.UUIDField()

    def validate_request_id(self, value):
        if not value.int:
            raise ValidationError("Invalid Testing request identity.")
        return value


class CursorInput(_StrictInput):
    after = serializers.UUIDField(required=False)


class BoundedTestingJSONParser(JSONParser):
    def parse(self, stream, media_type=None, parser_context=None):
        raw = stream.read(65537)
        if len(raw) > 65536:
            raise ParseError("Testing input exceeds the 64 KiB limit.")
        return super().parse(io.BytesIO(raw), media_type, parser_context)


class TestingWorkspaceView(ControlPlaneAuthenticatedView):
    parser_classes = [BoundedTestingJSONParser]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        if 200 <= response.status_code < 300 and request.user.is_authenticated:
            response["X-Hookstride-Project-Environment"] = "v1:testing"
        return response


def _workspace(request, workspace_id, roles=None, *, nowait=False):
    # Serialize workspace project budgets and revalidate actor and membership
    # under lock. No raw workspace or role value from the body is trusted.
    user = (
        get_user_model()
        .objects.select_for_update(nowait=nowait)
        .filter(
            pk=request.user.pk,
            is_active=True,
        )
        .first()
    )
    if user is None:
        raise NotFound()
    workspace = (
        Account.objects.select_for_update(no_key=True, nowait=nowait)
        .filter(
            pk=workspace_id,
            is_active=True,
        )
        .first()
    )
    if workspace is None:
        raise NotFound()
    member = (
        AccountMembership.objects.select_for_update(nowait=nowait)
        .filter(
            user_id=user.pk,
            account=workspace,
            is_active=True,
        )
        .first()
    )
    if member is None or member.role not in Role.values:
        raise NotFound()
    if roles is not None and member.role not in roles:
        raise PermissionDenied()
    token = (
        ControlToken.objects.select_for_update(nowait=nowait)
        .filter(
            pk=request.auth.pk,
            user_id=user.pk,
        )
        .first()
    )
    if (token is None or not token.is_usable() or token.purpose
            or token.login_method == ControlToken.LoginMethod.SAML):
        raise AuthenticationFailed("Session expired or revoked.")
    fresh = ControlPlaneTokenAuthentication().authenticate(request)
    if fresh is None or fresh[0].pk != user.pk or fresh[1].pk != token.pk:
        raise AuthenticationFailed("Session expired or revoked.")
    return workspace, member.role


def _project(workspace, project_id, *, nowait=False):
    project = (
        TestingWorkspaceProject.objects.select_for_update(nowait=nowait)
        .filter(
            account=workspace,
            pk=project_id,
        )
        .first()
    )
    if project is None:
        raise NotFound()
    return project


def _project_json(project, role):
    return {
        "id": project.pk,
        "account_id": project.account_id,
        "name": project.name,
        "environment": "testing",
        "is_active": True,
        "role": role,
        "updated_at": project.updated_at,
    }


def _receipt_json(receipt):
    return {
        "id": receipt.pk,
        "status": "simulated",
        "submitted_at": receipt.submitted_at,
        "expires_at": receipt.expires_at,
    }


class TestingProjectListView(TestingWorkspaceView):
    @extend_schema(operation_id="testing_workspace_project_list", responses={200: dict})
    @transaction.atomic
    def get(self, request, workspace_id):
        workspace, role = _workspace(request, workspace_id)
        projects = TestingWorkspaceProject.objects.filter(account=workspace).order_by("created_at")
        limit = workspace_project_allowance(workspace.pk).limit
        return Response(
            {
                "projects": [_project_json(project, role) for project in projects],
                "limit": limit,
            }
        )

    @extend_schema(request=ProjectInput, responses={201: dict, 409: dict})
    @transaction.atomic
    def post(self, request, workspace_id):
        workspace, role = _workspace(request, workspace_id, MANAGERS)
        serializer = ProjectInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        name = serializer.validated_data["name"]
        projects = TestingWorkspaceProject.objects.filter(account=workspace)
        limit = workspace_project_allowance(workspace.pk).limit
        if projects.filter(name=name).exists() or (limit is not None and projects.count() >= limit):
            return Response({"detail": "Testing project name or limit unavailable."}, status=409)
        project = projects.create(account=workspace, name=name)
        return Response(_project_json(project, role), status=201)


class TestingProjectDetailView(TestingWorkspaceView):
    @extend_schema(operation_id="testing_workspace_project_detail", responses={200: dict})
    @transaction.atomic
    def get(self, request, workspace_id, project_id):
        workspace, role = _workspace(request, workspace_id)
        return Response(_project_json(_project(workspace, project_id), role))

    @extend_schema(request=ProjectInput, responses={200: dict, 409: dict})
    @transaction.atomic
    def patch(self, request, workspace_id, project_id):
        workspace, role = _workspace(request, workspace_id, MANAGERS)
        project = _project(workspace, project_id)
        serializer = ProjectInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        name = serializer.validated_data["name"]
        if (
            TestingWorkspaceProject.objects.filter(
                account=workspace,
                name=name,
            )
            .exclude(pk=project.pk)
            .exists()
        ):
            return Response({"detail": "Testing project name unavailable."}, status=409)
        if name != project.name:
            project.name = name
            project.save(update_fields=["name", "updated_at"])
        return Response(_project_json(project, role))

    @extend_schema(request=ProjectInput, responses={204: None, 409: dict})
    @transaction.atomic
    def delete(self, request, workspace_id, project_id):
        workspace, _ = _workspace(request, workspace_id, MANAGERS)
        project = _project(workspace, project_id)
        serializer = ProjectInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data["name"] != project.name:
            return Response({"detail": "Testing project confirmation changed."}, status=409)
        project.delete()
        return Response(status=204)


class TestingSimulationListView(TestingWorkspaceView):
    @extend_schema(parameters=[CursorInput], responses={200: dict})
    @transaction.atomic
    def get(self, request, workspace_id, project_id):
        workspace, _ = _workspace(request, workspace_id)
        project = _project(workspace, project_id)
        serializer = CursorInput(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        rows = TestingWorkspaceSimulation.objects.filter(
            project=project,
            expires_at__gt=timezone.now(),
        )
        after = serializer.validated_data.get("after")
        if after is not None:
            if not rows.filter(pk=after).exists():
                raise NotFound()
            rows = rows.filter(pk__gt=after)
        page = list(rows.order_by("pk")[: MAX_READ_PAGE + 1])
        return Response(
            {
                "results": [_receipt_json(row) for row in page[:MAX_READ_PAGE]],
                "next_after": page[MAX_READ_PAGE - 1].pk if len(page) > MAX_READ_PAGE else None,
            }
        )

    @extend_schema(request=SimulationInput, responses={200: dict, 201: dict, 429: dict})
    @transaction.atomic
    def post(self, request, workspace_id, project_id):
        workspace, _ = _workspace(request, workspace_id, SIMULATORS)
        project = _project(workspace, project_id)
        serializer = SimulationInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        key = serializer.validated_data["request_id"]
        now = timezone.now()
        rows = TestingWorkspaceSimulation.objects.filter(project=project)
        current = rows.filter(expires_at__gt=now)
        prior = current.filter(request_id=key).first()
        if prior is not None:
            return Response(_receipt_json(prior))
        if current.count() >= MAX_RETAINED_PER_PROJECT:
            return Response({"detail": "Testing simulation allowance reached."}, status=429)
        rows.filter(expires_at__lte=now).delete()
        receipt = rows.create(
            project=project,
            request_id=key,
            submitted_at=now,
            expires_at=now + RETENTION,
        )
        return Response(_receipt_json(receipt), status=201)
