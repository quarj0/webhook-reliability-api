"""Owner-scoped, bounded audit export. Never include free text or secret-bearing metadata."""
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.billing.capacity_quote_api import CapacityView
from apps.billing.workspace_entitlements import feature_tier
from apps.controlplane.models import WorkspaceAuditEvent


class AuditExportView(CapacityView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = self.project(request, project_id)
        if feature_tier(project.account_id) != "team":
            raise PermissionDenied("Audit export requires Team or Custom.")
        rows = WorkspaceAuditEvent.objects.filter(account_id=project.account_id).order_by(
            "-created_at", "-id"
        ).values("id", "action", "actor_id", "created_at")[:1001]
        events = list(rows)
        return Response({"events": events[:1000], "truncated": len(events) > 1000})
