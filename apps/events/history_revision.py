"""Scoped, metadata-only delivery history invalidation for the dashboard SSE relay."""

import re

from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.events import go_history
from apps.events.dashboard_v3_scope import revalidate_scope
from apps.webhooks.models import Project

_REVISION = re.compile(r"[0-9a-f]{64}\Z")


class DeliveryHistoryRevisionThrottle(UserRateThrottle):
    scope = "delivery_history_revision"
    rate = "120/min"


class ProjectDeliveryHistoryRevisionView(ControlPlaneAuthenticatedView):
    throttle_classes = [DeliveryHistoryRevisionThrottle]

    @extend_schema(responses={200: dict, 409: dict})
    def get(self, request, project_id):
        if not request.path.startswith("/control/v2/"):
            raise Http404
        if request.query_params:
            raise ValidationError("This endpoint does not accept filters or cursors.")
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.VIEWER)
        if project.environment != Project.Environment.PRODUCTION:
            raise Http404
        if not go_history.uses_go_history(project):
            return Response(
                {"detail": "Live history is not commissioned for this project."}, status=409,
                headers={"Cache-Control": "private, no-store"},
            )
        data = go_history._read_v3(project, "delivery-history-revision/", {})
        revalidate_scope(request, project, membership)
        if (
            set(data) != {"project", "revision"}
            or data.get("project") != str(project.pk)
            or not isinstance(data.get("revision"), str)
            or not _REVISION.fullmatch(data["revision"])
        ):
            raise go_history.GoHistoryUnavailable
        return Response(data, headers={"Cache-Control": "private, no-store"})
