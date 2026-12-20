"""Project-scoped disclosure of delivery security policy, not runtime attestation."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership
from apps.controlplane.base import ControlPlaneAuthenticatedView


class ProjectDeliverySecurityPostureView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        # URL validation, filtered egress, and bounded/redacted diagnostics are
        # platform safety policy, never project-level feature switches. Django
        # cannot attest the current Go or Celery worker network from this view.
        return Response({
            "project_id": str(project.pk),
            "environment": project.environment,
            "policy_version": 1,
            "public_destination_policy": "required",
            "diagnostic_redaction_policy": "required",
            "runtime_verification": "not_attested",
        })
