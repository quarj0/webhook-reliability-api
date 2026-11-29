"""Control-token authenticated destination management.

Existing delivery API-key endpoints remain unchanged. All lookups are project-scoped.
"""

from django.conf import settings
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.destinations.reachability import require_reachable_destination
from apps.events.go_history import destination_health, uses_go_history
from apps.ingress.models import EndpointDeliveryContract
from apps.ingress.serializers import EndpointDeliveryContractSerializer
from apps.webhooks.models import Endpoint, generate_signing_secret
from apps.webhooks.serializers import (
    EndpointCreateSerializer,
    EndpointSecretRotationSerializer,
    EndpointSerializer,
)


class DestinationPagination(PageNumberPagination):
    page_size = 50


class DestinationListView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=EndpointSerializer(many=True))
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        queryset = Endpoint.objects.filter(project=project).order_by("-created_at")
        paginator = DestinationPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(
            EndpointSerializer(page, many=True).data
        )

    @extend_schema(
        request=EndpointCreateSerializer, responses={201: EndpointCreateSerializer}
    )
    def post(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        serializer = EndpointCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        require_reachable_destination(project, serializer.validated_data["url"])
        endpoint = serializer.save(project=project)
        # Signing secrets are never returned by list or detail GET.
        return Response(
            {
                "destination": EndpointSerializer(endpoint).data,
                "signing_secret": endpoint.signing_secret,
            },
            status=status.HTTP_201_CREATED,
        )


class DestinationDetailView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=EndpointSerializer)
    def get(self, request, project_id, destination_id):
        project, _ = get_project_membership(request.user, project_id)
        endpoint = get_object_or_404(Endpoint, pk=destination_id, project=project)
        return Response(EndpointSerializer(endpoint).data)

    @extend_schema(request=EndpointSerializer, responses=EndpointSerializer)
    def patch(self, request, project_id, destination_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        endpoint = get_object_or_404(Endpoint, pk=destination_id, project=project)
        serializer = EndpointSerializer(endpoint, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        new_url = serializer.validated_data.get("url")
        if new_url is not None and new_url != endpoint.url:
            require_reachable_destination(project, new_url)
        serializer.save()
        return Response(serializer.data)

    @extend_schema(request=None, responses={204: None, 409: dict})
    @transaction.atomic
    def delete(self, request, project_id, destination_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        endpoint = get_object_or_404(
            Endpoint.objects.select_for_update(),
            pk=destination_id,
            project=project,
        )
        try:
            endpoint.delete()
        except ProtectedError:
            return Response(
                {
                    "detail": (
                        "This destination has existing deliveries or routing references. "
                        "Pause it instead to preserve history."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class DestinationRotateSecretView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={200: EndpointSecretRotationSerializer})
    def post(self, request, project_id, destination_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        endpoint = get_object_or_404(Endpoint, pk=destination_id, project=project)
        endpoint.signing_secret = generate_signing_secret()
        endpoint.save(update_fields=["signing_secret", "updated_at"])
        return Response(
            {"endpoint": str(endpoint.pk), "signing_secret": endpoint.signing_secret}
        )


class DestinationDeliveryContractView(ControlPlaneAuthenticatedView):
    """Manage per-destination payload and header authentication without exposing credentials."""

    @extend_schema(responses={200: dict})
    def get(self, request, project_id, destination_id):
        if not settings.WEBHOOK_INGRESS_ENABLED:
            raise Http404
        project, _ = get_project_membership(request.user, project_id)
        endpoint = get_object_or_404(Endpoint, pk=destination_id, project=project)
        contract = EndpointDeliveryContract.objects.filter(endpoint=endpoint).first()
        if contract:
            return Response(EndpointDeliveryContractSerializer(contract).data)
        return Response(
            {
                "endpoint": str(endpoint.pk),
                "payload_format": "envelope",
                "field_map": {},
                "auth_mode": "signed",
                "credential_configured": False,
            }
        )

    @extend_schema(request=EndpointDeliveryContractSerializer, responses={200: dict})
    @transaction.atomic
    def post(self, request, project_id, destination_id):
        if not settings.WEBHOOK_INGRESS_ENABLED:
            raise Http404
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        endpoint = get_object_or_404(
            Endpoint.objects.select_for_update(),
            pk=destination_id,
            project=project,
        )
        contract = EndpointDeliveryContract.objects.filter(endpoint=endpoint).first()
        serializer = EndpointDeliveryContractSerializer(
            instance=contract,
            data=request.data,
            partial=contract is not None,
        )
        serializer.is_valid(raise_exception=True)
        contract = serializer.save(endpoint=endpoint)
        return Response(EndpointDeliveryContractSerializer(contract).data)


class DestinationRecoveryHealthView(ControlPlaneAuthenticatedView):
    """Read a private runtime observation after membership and destination checks."""

    @extend_schema(responses={200: dict, 404: dict, 503: dict})
    def get(self, request, project_id, destination_id):
        project, _ = get_project_membership(request.user, project_id)
        endpoint = get_object_or_404(Endpoint, pk=destination_id, project=project)
        if not uses_go_history(project):
            raise Http404
        snapshot = destination_health(project, endpoint.pk)
        # The latest control-plane pause takes precedence over stale synced state.
        snapshot["active"] = snapshot["active"] and endpoint.is_active
        response = Response(snapshot)
        response["Cache-Control"] = "no-store"
        return response
