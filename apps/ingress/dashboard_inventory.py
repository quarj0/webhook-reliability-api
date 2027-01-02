"""Read the route revisions used by the production dashboard."""
from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.ingress.control_api import _fresh_resource_read, _project, route_inventory_page
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import Project


class DashboardRouteInventoryView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = _project(request, project_id)
        if project.environment != Project.Environment.PRODUCTION:
            raise Http404
        routes, page = route_inventory_page(
            request,
            EventRoute.objects.filter(
                source__project=project,
                endpoint__project=project,
                source__routing=IncomingSource.Routing.RULES,
            ).select_related("source"),
        )
        rows = [
            {
                "id": str(route.pk),
                "source": str(route.source_id),
                "endpoint": str(route.endpoint_id),
                "event_pattern": route.effective_event_pattern,
                "conditions": route.conditions,
                "is_active": route.is_active,
                "is_source_default": route.is_source_default,
                "match_path": route.match_path,
                "match_value": route.match_value,
                "source_revision": route.source.updated_at.isoformat(),
            }
            for route in routes
        ]
        _fresh_resource_read(request, project)
        return Response(
            {"project_id": str(project.pk), "routes": rows, **page},
            headers={"Cache-Control": "private, no-store"},
        )
