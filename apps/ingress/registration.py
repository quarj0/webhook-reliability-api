"""A restricted token can register one source's references for one destination.

Project admin credentials are never shared with independent websites.
"""

from datetime import timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.billing.reference_capacity import get_or_create_binding, reference_capacity
from apps.webhooks.models import Endpoint

from .models import (
    IncomingSource,
    ReferenceBinding,
    ReferenceRegistrationKey,
)
from .views import IngressEnabledMixin, IngressIPThrottle


class KeyCreateInput(serializers.Serializer):
    source = serializers.UUIDField()
    endpoint = serializers.UUIDField()
    name = serializers.CharField(max_length=120)


class KeyListItem(serializers.ModelSerializer):
    masked_key = serializers.CharField(read_only=True)

    class Meta:
        model = ReferenceRegistrationKey
        fields = [
            "id",
            "source",
            "endpoint",
            "name",
            "masked_key",
            "is_active",
            "expires_at",
            "created_at",
        ]


class KeyCreated(KeyListItem):
    token = serializers.CharField(read_only=True)

    class Meta(KeyListItem.Meta):
        fields = [*KeyListItem.Meta.fields, "token"]


class RegisterReferenceInput(serializers.Serializer):
    reference = serializers.CharField(
        max_length=255, trim_whitespace=True, allow_blank=False
    )


class ReferenceTokenThrottle(SimpleRateThrottle):
    scope = "webhook_registration"

    def get_cache_key(self, request, view):
        header = request.META.get("HTTP_AUTHORIZATION", "")
        token = header.split(" ", 1)[-1][:40]
        addr = request.META.get("REMOTE_ADDR", "unknown")
        return self.cache_format % {
            "scope": self.scope,
            "ident": f"{addr}:{token}",
        }


class RegistrationKeyListCreateView(IngressEnabledMixin, APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        keys = ReferenceRegistrationKey.objects.filter(
            source__project=request.auth.project
        ).order_by("-created_at")[:100]
        return Response({"results": KeyListItem(keys, many=True).data,
                         "capacity": reference_capacity(request.auth.project, "registration_key")})

    @extend_schema(request=KeyCreateInput, responses={201: KeyCreated})
    def post(self, request):
        payload = KeyCreateInput(data=request.data)
        payload.is_valid(raise_exception=True)
        values = payload.validated_data
        project = request.auth.project
        source = get_object_or_404(
            IncomingSource,
            id=values["source"],
            project=project,
            is_active=True,
            routing=IncomingSource.Routing.REFERENCE,
        )
        endpoint = get_object_or_404(
            Endpoint, id=values["endpoint"], project=project, is_active=True
        )
        key, raw = ReferenceRegistrationKey.issue(
            source=source,
            endpoint=endpoint,
            name=values["name"],
            expires_at=timezone.now() + timedelta(days=90),
        )
        return Response(
            {**KeyListItem(key).data, "token": raw}, status=status.HTTP_201_CREATED
        )


class RegistrationKeyRevokeView(IngressEnabledMixin, APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: KeyListItem})
    def post(self, request, id):
        key = get_object_or_404(
            ReferenceRegistrationKey,
            pk=id,
            source__project=request.auth.project,
        )
        key.is_active = False
        key.save(update_fields=["is_active"])
        return Response(KeyListItem(key).data)


class RegisterReferenceView(IngressEnabledMixin, APIView):
    """Write-only credential scoped to a single source and destination."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [IngressIPThrottle, ReferenceTokenThrottle]

    @extend_schema(
        request=RegisterReferenceInput,
        responses={201: OpenApiTypes.OBJECT, 200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        header = request.META.get("HTTP_AUTHORIZATION", "")
        scheme, _, raw = header.partition(" ")
        if scheme.lower() != "bearer" or not raw.startswith("whrr_") or len(raw) > 160:
            return Response({"detail": "Invalid registration credential."}, status=401)
        prefix = raw.split("_", 2)
        if len(prefix) != 3 or len(prefix[1]) != 16:
            return Response({"detail": "Invalid registration credential."}, status=401)

        key = (
            ReferenceRegistrationKey.objects.select_related(
                "source__project__account", "endpoint"
            )
            .filter(prefix=prefix[1])
            .first()
        )
        if key is None or not key.matches(raw) or not key.is_usable():
            return Response({"detail": "Invalid registration credential."}, status=401)

        serializer = RegisterReferenceInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        reference = serializer.validated_data["reference"]

        # A token can only bind references to its assigned endpoint.
        with transaction.atomic():
            binding, created = get_or_create_binding(
                source=key.source,
                reference=reference,
                defaults={"endpoint": key.endpoint},
            )
            if binding.endpoint_id != key.endpoint_id:
                return Response(
                    {"detail": "Reference is already assigned."}, status=409
                )
        return Response(
            {"id": str(binding.id), "reference": binding.reference},
            status=201 if created else 200,
        )
