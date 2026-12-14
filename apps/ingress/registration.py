"""A restricted token can register one source's references for one destination.

Project admin credentials are never shared with independent websites.
"""

from datetime import timedelta

from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.billing.reference_capacity import reference_capacity
from apps.webhooks.models import Endpoint

from .models import (
    IncomingSource,
    ReferenceRegistrationKey,
)
from .views import IngressEnabledMixin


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
