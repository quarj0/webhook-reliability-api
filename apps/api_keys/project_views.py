"""Project-key management endpoints; no user or operator-token impersonation."""

from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.alerts.models import FailureAlertOutbox, FailureAlertPreference
from apps.alerts.tasks import owner_is_verified
from apps.api_keys.project_access import ProjectResourceMixin, resource_project
from apps.api_keys.scopes import key_allows_scope
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.destinations.api_views import DestinationPagination
from apps.destinations.reachability import require_reachable_destination
from apps.ingress.control_api import (
    IncomingBindingsView,
    IncomingSourceDetailView,
    IncomingSourcesView,
    SourceInput,
    delete_workspace_reference_binding,
    shopify_ingest_origin,
)
from apps.ingress.models import IncomingSource
from apps.ingress.native_setup import NATIVE_SETUP_PROVIDERS
from apps.ingress.route_lifecycle import (
    IncomingRouteLifecycleCollectionView,
    IncomingRouteLifecycleDetailView,
    RouteLifecycleEditInput,
)
from apps.ingress.source_lifecycle import IncomingSourceLifecycleView
from apps.ingress.source_volume import source_volume_24h
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import Endpoint
from apps.webhooks.serializers import (
    EndpointCreateSerializer,
    EndpointSerializer,
    UsageMonthlySerializer,
)
from apps.webhooks.usage import get_current_usage


def _only_fields(request, fields):
    if not isinstance(request.data, dict) or set(request.data) - set(fields):
        raise ValidationError("Unsupported resource fields.")


class ProjectKeyDestinationsView(ProjectResourceMixin, ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict}, operation_id="project_key_destinations_list")
    def get(self, request, project_id):
        project = resource_project(request, project_id)
        queryset = Endpoint.objects.filter(project=project).order_by("-created_at", "pk")
        paginator = DestinationPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(EndpointSerializer(page, many=True).data)

    @extend_schema(request=EndpointCreateSerializer, responses={201: dict})
    def post(self, request, project_id):
        project = resource_project(request, project_id)
        _only_fields(request, {"name", "url", "signing_protocol", "is_active"})
        serializer = EndpointCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        require_reachable_destination(project, serializer.validated_data["url"])
        endpoint = serializer.save(project=project)
        return Response(
            {"id": str(endpoint.pk), "signing_secret": endpoint.signing_secret},
            status=status.HTTP_201_CREATED,
        )


class ProjectKeyDestinationView(ProjectResourceMixin, ControlPlaneAuthenticatedView):
    @extend_schema(responses=EndpointSerializer, operation_id="project_key_destination_retrieve")
    def get(self, request, project_id, destination_id):
        project = resource_project(request, project_id)
        endpoint = get_object_or_404(Endpoint, pk=destination_id, project=project)
        return Response(EndpointSerializer(endpoint).data)

    @extend_schema(request=EndpointSerializer, responses={200: dict})
    def patch(self, request, project_id, destination_id):
        project = resource_project(request, project_id)
        _only_fields(request, {"name", "url", "is_active"})
        endpoint = get_object_or_404(
            Endpoint, pk=destination_id, project=project, transport=Endpoint.Transport.HTTP,
        )
        serializer = EndpointSerializer(
            endpoint, data=request.data, partial=True, context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        new_url = serializer.validated_data.get("url")
        if new_url is not None and new_url != endpoint.url:
            require_reachable_destination(project, new_url)
        endpoint = serializer.save()
        return Response({"id": str(endpoint.pk), "updated": True})


class ProjectKeySourcesView(ProjectResourceMixin, IncomingSourcesView):
    @extend_schema(request=SourceInput, responses={201: dict})
    def post(self, request, project_id):
        if not isinstance(request.data, dict):
            raise ValidationError("Provide a source configuration object.")
        if request.data.get("default_destination") and not key_allows_scope(
            request.auth.scopes, "routes:write",
        ):
            raise PermissionDenied("Creating a default route also requires routes:write.")
        provider = request.data.get("provider")
        if not isinstance(provider, str) or provider not in (
            {"custom", "shopify"} | set(NATIVE_SETUP_PROVIDERS)
        ):
            raise ValidationError("Choose a supported Go ingress provider.")
        if not shopify_ingest_origin(resource_project(request, project_id)):
            raise ValidationError("Go ingress is unavailable for this project.")
        return super().post(request, project_id)

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        if request.query_params.get("sort") == "volume" and not key_allows_scope(
            request.auth.scopes, "metrics:read",
        ):
            raise PermissionDenied("Volume sorting requires metrics:read.")
        response = super().get(request, project_id)
        if not key_allows_scope(request.auth.scopes, "metrics:read"):
            for source in response.data["sources"]:
                source.pop("accepted_24h", None)
        return response


class ProjectKeySourceView(ProjectResourceMixin, IncomingSourceDetailView):
    pass


class ProjectKeySourceStateView(ProjectResourceMixin, IncomingSourceLifecycleView):
    http_method_names = ["get", "patch", "head", "options"]


class ProjectKeyRoutesView(ProjectResourceMixin, IncomingRouteLifecycleCollectionView):
    pass


class ProjectKeyRouteView(ProjectResourceMixin, IncomingRouteLifecycleDetailView):
    @extend_schema(request=RouteLifecycleEditInput, responses={200: dict, 202: dict})
    def patch(self, request, project_id, route_id):
        response = super().patch(request, project_id, route_id)
        if response.status_code < 400 and not key_allows_scope(request.auth.scopes, "routes:read"):
            response.data.pop("route", None)
        return response


class ProjectKeyBindingsView(ProjectResourceMixin, IncomingBindingsView):
    pass


class ProjectKeyBindingView(ProjectResourceMixin, ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={204: None})
    def delete(self, request, project_id, binding_id):
        project = resource_project(request, project_id)
        return delete_workspace_reference_binding(project, binding_id)


class ProjectKeyAlertsView(ProjectResourceMixin, ControlPlaneAuthenticatedView):
    """Manage an existing verified owner recipient, never substitute a key principal."""

    @staticmethod
    def _snapshot(project, preference):
        events = FailureAlertOutbox.objects.filter(
            project=project, created_at__gte=timezone.now() - timedelta(hours=24),
        )
        return {
            "enabled": bool(preference and preference.enabled and owner_is_verified(preference)),
            "recipient_configured": bool(preference and owner_is_verified(preference)),
            "suppressed_last_24h": events.filter(
                status=FailureAlertOutbox.Status.SUPPRESSED,
            ).count(),
            "pending_last_24h": events.filter(status__in=[
                FailureAlertOutbox.Status.PENDING, FailureAlertOutbox.Status.SENDING,
            ]).count(),
        }

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = resource_project(request, project_id)
        preference = FailureAlertPreference.objects.filter(project=project).first()
        return Response(self._snapshot(project, preference))

    @extend_schema(request={"application/json": dict}, responses={200: dict})
    def put(self, request, project_id):
        project = resource_project(request, project_id)
        if (
            not isinstance(request.data, dict) or set(request.data) != {"enabled"}
            or type(request.data["enabled"]) is not bool
        ):
            raise ValidationError("Provide only an enabled boolean.")
        preference = get_object_or_404(
            FailureAlertPreference.objects.select_for_update(), project=project,
        )
        enabled = request.data["enabled"]
        if enabled and not owner_is_verified(preference):
            raise ValidationError("A verified workspace owner recipient is required.")
        if not enabled:
            FailureAlertOutbox.objects.filter(
                project=project, status__in=[
                    FailureAlertOutbox.Status.PENDING, FailureAlertOutbox.Status.SENDING,
                ],
            ).update(
                status=FailureAlertOutbox.Status.SUPPRESSED,
                lease_id=None, lease_until=None, next_attempt_at=None,
            )
        preference.enabled = enabled
        preference.save(update_fields=["enabled", "updated_at"])
        return Response({"enabled": enabled})


class ProjectKeyDetailView(ProjectResourceMixin, ControlPlaneAuthenticatedView):
    """Project metadata only; no user, account, membership or billing records."""

    @extend_schema(responses={200: dict}, operation_id="project_key_detail")
    def get(self, request, project_id):
        project = resource_project(request, project_id)
        return Response({
            "id": str(project.pk),
            "name": project.name,
            "slug": project.slug,
            "environment": project.environment,
            "is_active": project.is_active,
            "created_at": project.created_at,
        })


class ProjectKeyUsageView(ProjectResourceMixin, ControlPlaneAuthenticatedView):
    @extend_schema(responses=UsageMonthlySerializer)
    def get(self, request, project_id):
        project = resource_project(request, project_id)
        usage = get_current_usage(project)
        allowance = usage_snapshot(project, current=usage)
        return Response(UsageMonthlySerializer(usage, context={"allowance": allowance}).data)


class ProjectKeyResourceCapabilityView(APIView):
    """Global public edge readiness receipt; never exposes tenant data."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(responses={200: dict, 503: dict}, auth=[])
    def get(self, request):
        ready = False
        if settings.WEBHOOK_INGRESS_ENABLED:
            with connection.cursor() as cursor:
                if connection.vendor == "postgresql":
                    cursor.execute("""
                        SELECT EXISTS (
                            SELECT FROM pg_constraint
                            WHERE conrelid='webhooks_apikey'::regclass
                                AND conname='wh_api_key_project_scopes_v3' AND convalidated
                        )
                    """)
                elif connection.vendor == "sqlite":
                    cursor.execute("""
                        SELECT EXISTS (SELECT 1 FROM sqlite_master WHERE type='trigger'
                            AND name='wh_api_key_project_scopes_v3')
                    """)
                else:
                    return Response(status=503, headers={"Cache-Control": "private, no-store"})
                ready = bool(cursor.fetchone()[0])
        return Response(
            {"available": ready}, status=200 if ready else 503,
            headers={
                "Cache-Control": "private, no-store",
                **({"X-Hookstride-Scoped-Resource-Keys": "whrks-v3"} if ready else {}),
            },
        )


class ProjectKeySourceMetricsView(ProjectResourceMixin, ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = resource_project(request, project_id)
        sources = list(IncomingSource.objects.filter(project=project).only(
            "pk", "provider", "go_managed", "project_id",
        ))
        end = timezone.now()
        volume = source_volume_24h(project, sources, window_end=end)
        return Response({
            "window": "24h", "as_of": end,
            "sources": [
                {"id": str(source.pk), "accepted": volume.get(str(source.pk))}
                for source in sources
            ],
        })
