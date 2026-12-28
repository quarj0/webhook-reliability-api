"""projects API controllers for the Hookstride Control API."""

from django.db import IntegrityError, connection, transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import slugify
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.go_allowance_observation import observe_current_workspace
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
from apps.ingress.models import IncomingSource
from apps.projects.creation import create_project
from apps.projects.deletion import deactivate_project
from apps.projects.initial_key import issue_initial_key, wants_initial_key
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import APIKey, Endpoint, Project, UsageMonthly
from apps.webhooks.serializers import UsageMonthlySerializer
from apps.webhooks.usage import current_period_start, get_current_usage


def _attach_project_reports(projects, rows):
    # Group separately to avoid multiplying endpoints, sources and keys in a join.
    ids = [project.pk for project in projects]

    def counts(query):
        return dict(
            query.filter(project_id__in=ids).order_by().values("project_id")
            .annotate(total=Count("pk")).values_list("project_id", "total")
        )

    destinations = counts(Endpoint.objects.all())
    sources = counts(IncomingSource.objects.all())
    keys = counts(APIKey.objects.filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()),
        Q(scopes__isnull=True) | Q(project__django_admission_epoch__isnull=False),
        is_active=True, revoked_at__isnull=True,
    ))
    events = {
        pk: local + reconciled
        for pk, local, reconciled in UsageMonthly.objects.filter(
            project_id__in=ids, period_start=current_period_start(),
        ).values_list("project_id", "events_ingested", "go_events_ingested")
    }
    for project, row in zip(projects, rows, strict=True):
        row["report"] = {
            "synced_at": project.data_plane_synced_at if project.django_admission_epoch else None,
            "events": events.get(project.pk, 0),
            "destinations": destinations.get(project.pk, 0),
            "sources": sources.get(project.pk, 0),
            "active_keys": keys.get(project.pk, 0),
        }


class ProjectListCreateView(ControlPlaneAuthenticatedView):
    @extend_schema(
        parameters=[ProjectEnvironmentFilterSerializer],
        responses=ControlProjectSerializer(many=True),
    )
    def get(self, request):
        # An ambiguous environment cannot produce a scoped inventory receipt.
        if len(request.query_params.getlist("environment")) > 1:
            raise ValidationError({"environment": ["Choose exactly one environment."]})
        filters = ProjectEnvironmentFilterSerializer(data=request.query_params)
        filters.is_valid(raise_exception=True)
        environment = filters.validated_data["environment"]
        memberships = AccountMembership.objects.filter(
            user=request.user,
            is_active=True,
            account__is_active=True,
        )
        saml_account_id = getattr(request.auth, "saml_account_id", None)
        if saml_account_id is not None:
            memberships = memberships.filter(account_id=saml_account_id)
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
        rows = ControlProjectSerializer(projects, many=True, context={"role_map": role_map}).data
        if (
            environment == Project.Environment.PRODUCTION
            and request.headers.get("X-Hookstride-Project-Report") == "1"
        ):
            _attach_project_reports(projects, rows)
        # This receipt confirms the actual authenticated, environment-scoped
        # inventory above, including empty results. It is not an authorization
        # token: callers must still validate the requested project and role
        # against these fresh rows and the operation's own authorization.
        return Response(rows, headers={
            "Cache-Control": "private, no-store",
            "X-Hookstride-Project-Environment": f"v1:{environment}",
        })

    @extend_schema(request=ProjectCreateSerializer, responses={201: ControlProjectSerializer})
    @transaction.atomic
    def post(self, request):
        serializer = ProjectCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        saml_account_id = getattr(request.auth, "saml_account_id", None)
        if saml_account_id is not None and data["account_id"] != saml_account_id:
            raise PermissionDenied("This workspace is outside the SAML session.")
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

        if Project.objects.filter(account=membership.account, slug=data["slug"]).exists():
            raise ValidationError({"slug": "A project with this slug already exists."})

        try:
            project = create_project(
                account_id=membership.account_id,
                name=data["name"],
                slug=data["slug"],
                environment=data["environment"],
            )
        except IntegrityError as exc:
            raise ValidationError({"slug": "A project with this slug already exists."}) from exc

        payload = ControlProjectSerializer(
            project,
            context={"role_map": {str(project.account_id): membership.role}},
        ).data
        if wants_initial_key(request):
            payload["initial_api_key"] = issue_initial_key(project)
        return Response(
            payload,
            status=status.HTTP_201_CREATED,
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


class ProjectAllowanceView(ControlPlaneAuthenticatedView):
    """Fresh, scoped allowance only: no usage-row creation or history query."""

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        # Atomic read snapshot prevents a concurrent usage publication from
        # producing a newer timestamp paired with older counters (or vice versa).
        with transaction.atomic():
            # A normal hosted request is a standalone transaction. TestCase or
            # an enclosing transaction must never attempt to reset isolation.
            if connection.vendor == "postgresql" and len(connection.atomic_blocks) == 1:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    cursor.execute("SET LOCAL statement_timeout = '3s'")
            project, _ = get_project_membership(request.user, project_id)
            if project.environment != Project.Environment.PRODUCTION:
                raise PermissionDenied("This allowance is only available for Production projects.")
            period = current_period_start()
            observation, complete, basis = observe_current_workspace(project, period)
            return Response({
                "project": str(project.pk),
                "workspace": str(project.account_id),
                "environment": project.environment,
                "allowance": usage_snapshot(
                    project, observation=observation, observation_complete=complete,
                    observation_basis=basis, observation_period=period,
                ),
            }, headers={"Cache-Control": "private, no-store"})
