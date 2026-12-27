"""projects API controllers for the Hookstride Control API."""

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils.text import slugify
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.controlplane.serializers import (
    ControlProjectSerializer,
    ProjectCreateSerializer,
    ProjectEnvironmentFilterSerializer,
    ProjectSubscriptionSerializer,
    ProjectUpdateSerializer,
    ProjectUsageResponseSerializer,
)
from apps.projects.creation import create_project
from apps.projects.deletion import deactivate_project
from apps.projects.initial_key import issue_initial_key, wants_initial_key
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import Project, UsageMonthly
from apps.webhooks.serializers import UsageMonthlySerializer
from apps.webhooks.usage import get_current_usage


class ProjectListCreateView(ControlPlaneAuthenticatedView):
    @extend_schema(
        parameters=[ProjectEnvironmentFilterSerializer],
        responses=ControlProjectSerializer(many=True),
    )
    def get(self, request):
        filters = ProjectEnvironmentFilterSerializer(data=request.query_params)
        filters.is_valid(raise_exception=True)
        environment = filters.validated_data["environment"]
        memberships = AccountMembership.objects.filter(
            user=request.user,
            is_active=True,
            account__is_active=True,
        )
        cli_workspace_id = getattr(request.auth, "cli_workspace_id", None)
        if cli_workspace_id is not None:
            if environment != Project.Environment.PRODUCTION:
                raise PermissionDenied("This project environment is outside the CLI session.")
            memberships = memberships.filter(account_id=cli_workspace_id)
        role_map = {str(item.account_id): item.role for item in memberships}
        projects = (
            Project.objects.select_related("account", "subscription")
            .filter(account_id__in=role_map, is_active=True, environment=environment)
            .order_by("account__name", "name")
        )
        return Response(
            ControlProjectSerializer(
                projects,
                many=True,
                context={"role_map": role_map},
            ).data
        )

    @extend_schema(
        request=ProjectCreateSerializer, responses={201: ControlProjectSerializer}
    )
    @transaction.atomic
    def post(self, request):
        serializer = ProjectCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        cli_workspace_id = getattr(request.auth, "cli_workspace_id", None)
        if cli_workspace_id is not None and (
            data["account_id"] != cli_workspace_id
            or data["environment"] != Project.Environment.PRODUCTION
        ):
            raise PermissionDenied(
                "This workspace or project environment is outside the CLI session."
            )
        if cli_workspace_id is not None and request.headers.get("X-Hookstride-Initial-Key") == "1":
            raise PermissionDenied("Issue delivery API keys separately in your dashboard.")
        membership = get_object_or_404(
            AccountMembership.objects.select_related("account"),
            account_id=data["account_id"],
            user=request.user,
            is_active=True,
            account__is_active=True,
        )
        require_role(membership, AccountMembership.Role.ADMIN)

        if Project.objects.filter(
            account=membership.account, slug=data["slug"]
        ).exists():
            raise ValidationError({"slug": "A project with this slug already exists."})

        try:
            project = create_project(
                account_id=membership.account_id,
                name=data["name"],
                slug=data["slug"],
                environment=data["environment"],
            )
        except IntegrityError as exc:
            raise ValidationError(
                {"slug": "A project with this slug already exists."}
            ) from exc

        payload = ControlProjectSerializer(
            project, context={"role_map": {str(project.account_id): membership.role}},
        ).data
        if wants_initial_key(request):
            payload["initial_api_key"] = issue_initial_key(project)
        return Response(
            payload, status=status.HTTP_201_CREATED,
            headers={"Cache-Control": "private, no-store"},
        )


class ProjectDetailView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=ControlProjectSerializer)
    def get(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        return Response(
            ControlProjectSerializer(
                project,
                context={"role_map": {str(project.account_id): membership.role}},
            ).data
        )


    @extend_schema(request=ProjectUpdateSerializer, responses=ControlProjectSerializer)
    def patch(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.ADMIN)
        serializer = ProjectUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        changes = serializer.validated_data
        if "name" in changes and "slug" not in changes and changes["name"] != project.name:
            base = slugify(changes["name"])[:80] or "project"
            if Project.objects.filter(
                account=project.account, slug=base,
            ).exclude(pk=project.pk).exists():
                base = f"{base[:47]}-{project.id.hex}"
            changes["slug"] = base

        if "slug" in changes and Project.objects.filter(
            account=project.account, slug=changes["slug"]
        ).exclude(pk=project.pk).exists():
            raise ValidationError({"slug": "A project with this slug already exists."})

        for field, value in changes.items():
            setattr(project, field, value)
        try:
            with transaction.atomic():
                project.save(update_fields=[*changes, "updated_at"])
        except IntegrityError as exc:
            raise ValidationError(
                {"slug": "A project with this slug already exists."}
            ) from exc

        return Response(
            ControlProjectSerializer(
                project, context={"role_map": {str(project.account_id): membership.role}}
            ).data
        )

    @extend_schema(responses={204: None})
    def delete(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        deactivate_project(
            project=project, actor=request.user,
            confirmation_name=request.data.get("confirmation_name"),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProjectUsageView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=ProjectUsageResponseSerializer)
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        current = get_current_usage(project)
        history = UsageMonthly.objects.filter(project=project).order_by(
            "-period_start"
        )[:12]
        subscription = getattr(project, "subscription", None)
        allowance = usage_snapshot(project, current=current)
        context = {"allowance": allowance}
        return Response(
            {
                "current": UsageMonthlySerializer(current, context=context).data,
                "allowance": allowance,
                "history": UsageMonthlySerializer(history, many=True, context=context).data,
                "subscription": (
                    ProjectSubscriptionSerializer(subscription).data
                    if subscription
                    else None
                ),
            }
        )
