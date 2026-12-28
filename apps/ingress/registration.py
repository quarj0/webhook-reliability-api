"""A restricted token can register one source's references for one destination.

Project admin credentials are never shared with independent websites.
"""

import re
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.billing.reference_capacity import get_or_create_binding, reference_capacity
from apps.webhooks.models import Account, Endpoint, Project

from .models import (
    IncomingSource,
    ReferenceRegistrationKey,
)
from .reference_store import publish_reference_binding, reference_target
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


class V2RegisterReferenceInput(RegisterReferenceInput):
    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) != {"reference"}:
            raise serializers.ValidationError({"reference": "Send only the reference field."})
        if not isinstance(data["reference"], str):
            raise serializers.ValidationError({"reference": "Expected a string."})
        return super().to_internal_value(data)


_REGISTRATION_TOKEN = re.compile(r"whrr_([0-9a-f]{16})_[A-Za-z0-9_-]{43}")


def registration_credential(request):
    value = request.META.get("HTTP_AUTHORIZATION", "")
    if len(value) > 160:
        return None, None
    scheme, _, raw = value.partition(" ")
    match = _REGISTRATION_TOKEN.fullmatch(raw)
    return (raw, match[1]) if scheme.lower() == "bearer" and match else (None, None)


def invalid_registration_credential():
    return Response(
        {"detail": "Invalid registration credential."},
        status=401,
        headers={"Cache-Control": "private, no-store", "WWW-Authenticate": "Bearer"},
    )


class ReferenceTokenThrottle(SimpleRateThrottle):
    scope = "webhook_registration"

    def get_cache_key(self, request, view):
        _, prefix = registration_credential(request)
        addr = request.META.get("REMOTE_ADDR", "unknown")
        return self.cache_format % {
            "scope": self.scope,
            "ident": f"{addr}:{prefix or 'invalid'}",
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
        if source.uses_go:
            return Response(
                {"detail": "Use the v2 registration-key API for Go reference routing."},
                status=status.HTTP_409_CONFLICT,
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

    reference_input = RegisterReferenceInput

    @extend_schema(
        request=RegisterReferenceInput,
        responses={201: OpenApiTypes.OBJECT, 200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        raw, prefix = registration_credential(request)
        if not raw:
            return invalid_registration_credential()

        # Authenticate before exposing request validation and take no tenant row
        # locks for bad credentials. Never trust these pre-lock ownership rows.
        candidate = (
            ReferenceRegistrationKey.objects
            .filter(prefix=prefix)
            .values("id", "source_id", "source__project_id", "source__project__account_id",
                    "endpoint_id", "key_hash")
            .first()
        )
        if candidate is None or not ReferenceRegistrationKey(
            key_hash=candidate["key_hash"],
        ).matches(raw):
            return invalid_registration_credential()

        serializer = self.reference_input(data=request.data)
        serializer.is_valid(raise_exception=True)
        reference = serializer.validated_data["reference"]

        with transaction.atomic():
            # Match the control-plane workspace -> project -> source -> endpoint
            # lock order. Recheck the credential under its row lock so a revoke
            # that completes first cannot leave a stale grant authorizing a bind.
            account_id = candidate["source__project__account_id"]
            account = Account.objects.select_for_update(no_key=True).filter(
                pk=account_id, is_active=True,
            ).first()
            project = Project.objects.select_for_update(no_key=True).filter(
                pk=candidate["source__project_id"], account_id=account_id,
                is_active=True,
            ).first() if account else None
            source = IncomingSource.objects.select_for_update(no_key=True).filter(
                pk=candidate["source_id"], project=project,
                routing=IncomingSource.Routing.REFERENCE, is_active=True,
            ).first() if project else None
            endpoint = Endpoint.objects.select_for_update(no_key=True).filter(
                pk=candidate["endpoint_id"], project=project, is_active=True,
            ).first() if source else None
            key = ReferenceRegistrationKey.objects.select_for_update(no_key=True).filter(
                pk=candidate["id"], prefix=prefix, source=source, endpoint=endpoint,
                is_active=True, expires_at__gt=timezone.now(),
            ).first() if endpoint else None
            if not key or not key.matches(raw):
                return invalid_registration_credential()

            unavailable = self.unavailable_response(source, project)
            if unavailable is not None:
                return unavailable
            binding, created = get_or_create_binding(
                source=source, reference=reference, defaults={"endpoint": endpoint},
            )
            if binding.endpoint_id != endpoint.id:
                return Response(
                    {"detail": "Reference is already assigned."}, status=409,
                    headers={"Cache-Control": "private, no-store"},
                )
        if not self.confirm_publication(source, project, endpoint, binding):
            return self.registration_unavailable()
        return Response(
            {"id": str(binding.id), "reference": binding.reference},
            status=201 if created else 200,
            headers={"Cache-Control": "private, no-store"},
        )

    @staticmethod
    def registration_unavailable():
        return Response(
            {
                "detail": "This reference source is not ready to accept registrations. "
                          "Retry the same reference.",
            },
            status=503,
            headers={"Cache-Control": "private, no-store"},
        )

    def unavailable_response(self, source, project):
        if source.uses_go:
            return self.registration_unavailable()
        return None

    def confirm_publication(self, source, project, endpoint, binding):
        return True


class V2RegisterReferenceView(RegisterReferenceView):
    """Canonical write-only registration for sources with an active intake path."""

    reference_input = V2RegisterReferenceInput
    parser_classes = (JSONParser,)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    @extend_schema(
        request=V2RegisterReferenceInput,
        responses={201: OpenApiTypes.OBJECT, 200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        return super().post(request)

    def unavailable_response(self, source, project):
        if project.environment != Project.Environment.PRODUCTION:
            return self.registration_unavailable()
        if source.uses_go:
            if (
                source.provider != IncomingSource.Provider.CUSTOM
                or reference_target(project=project) is None
            ):
                return self.registration_unavailable()
        elif not settings.LEGACY_WEBHOOK_API_ENABLED:
            return self.registration_unavailable()
        return None

    def confirm_publication(self, source, project, endpoint, binding):
        if not source.uses_go:
            return True
        return publish_reference_binding(
            workspace=project.account_id, project=project.id, source=source.id,
            destination=endpoint.id, binding=binding.id, reference=binding.reference,
        )
