
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework.generics import (
    ListCreateAPIView,
    RetrieveUpdateAPIView,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .allowances import usage_snapshot
from .models import Endpoint, generate_signing_secret
from .serializers import (
    EndpointCreateSerializer,
    EndpointSecretRotationSerializer,
    EndpointSerializer,
    ProjectSerializer,
    UsageMonthlySerializer,
)
from .usage import get_current_usage


class ProjectDetailView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=ProjectSerializer)
    def get(self, request):
        return Response(ProjectSerializer(request.auth.project).data)


class UsageView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=UsageMonthlySerializer)
    def get(self, request):
        project = request.auth.project
        usage = get_current_usage(project)
        allowance = usage_snapshot(project, current=usage)
        return Response(UsageMonthlySerializer(usage, context={"allowance": allowance}).data)


class EndpointListCreateView(ListCreateAPIView):
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Endpoint.objects.filter(project=self.request.auth.project)

    def get_serializer_class(self):
        if self.request.method == "POST":
            return EndpointCreateSerializer
        return EndpointSerializer

    def perform_create(self, serializer):
        serializer.save(project=self.request.auth.project)


class EndpointDetailView(RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = EndpointSerializer
    lookup_field = "id"
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        return Endpoint.objects.filter(project=self.request.auth.project)


class EndpointRotateSecretView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses=EndpointSecretRotationSerializer)
    def post(self, request, id):
        endpoint = get_object_or_404(
            Endpoint,
            id=id,
            project=request.auth.project,
        )
        endpoint.signing_secret = generate_signing_secret()
        endpoint.save(update_fields=["signing_secret", "updated_at"])
        return Response(
            {
                "endpoint": str(endpoint.id),
                "signing_secret": endpoint.signing_secret,
            }
        )
