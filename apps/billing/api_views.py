"""billing API controllers for the Hookstride Control API."""

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import ProjectSubscription
from apps.controlplane.serializers import ProjectSubscriptionSerializer


class ProjectSubscriptionView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=ProjectSubscriptionSerializer)
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        subscription = get_object_or_404(ProjectSubscription, project=project)
        return Response(ProjectSubscriptionSerializer(subscription).data)
