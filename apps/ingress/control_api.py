"""Scoped incoming-provider configuration for authenticated Hookstride workspaces."""

from django.conf import settings
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.ingress.models import (
    EventRoute,
    IncomingSource,
    ReferenceBinding,
    ReferenceRegistrationKey,
    new_source_secret,
)
from apps.ingress.verification import valid_event_pattern, valid_match_path
from apps.webhooks.models import Endpoint


class SourceInput(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    provider = serializers.ChoiceField(choices=IncomingSource.Provider.choices)
    routing = serializers.ChoiceField(choices=IncomingSource.Routing.choices)
    reference_path = serializers.CharField(max_length=160, required=False, allow_blank=True)
    signing_secret = serializers.CharField(
        max_length=255, required=False, allow_blank=True, trim_whitespace=False,
    )

    def validate(self, attrs):
        provider = attrs["provider"]
        secret = attrs.get("signing_secret", "")
        if provider not in ("custom", "stripe") and not secret:
            raise ValidationError({"signing_secret": "Provider signing secret required."})
        if provider == "stripe" and secret and not secret.startswith("whsec_"):
            raise ValidationError({"signing_secret": "Stripe secrets must start with whsec_."})
        path = attrs.get("reference_path", "")
        if path and not valid_match_path(path):
            raise ValidationError({"reference_path": "Invalid JSON field path."})
        return attrs


class SourceSecretInput(serializers.Serializer):
    signing_secret = serializers.CharField(max_length=255, trim_whitespace=False)


class RouteInput(serializers.Serializer):
    source = serializers.UUIDField()
    endpoint = serializers.UUIDField()
    event_pattern = serializers.CharField(max_length=160, default="*")
    match_path = serializers.CharField(max_length=160, allow_blank=True, required=False)
    match_value = serializers.CharField(max_length=255, allow_blank=True, required=False)

    def validate(self, attrs):
        if not valid_event_pattern(attrs["event_pattern"]):
            raise ValidationError({"event_pattern": "Invalid event pattern."})
        path = attrs.get("match_path", "")
        value = attrs.get("match_value", "")
        if bool(path) != bool(value) or (path and not valid_match_path(path)):
            raise ValidationError({"match_path": "Invalid selector fields."})
        return attrs


class BindingInput(serializers.Serializer):
    source = serializers.UUIDField()
    endpoint = serializers.UUIDField()
    reference = serializers.CharField(max_length=255)


class RegistrationInput(serializers.Serializer):
    source = serializers.UUIDField()
    endpoint = serializers.UUIDField()
    name = serializers.CharField(max_length=120)
    expires_days = serializers.IntegerField(min_value=1, max_value=365, default=90)


def _project(request, project_id, *, write=False):
    if not settings.WEBHOOK_INGRESS_ENABLED:
        from django.http import Http404
        raise Http404
    project, member = get_project_membership(request.user, project_id)
    if write:
        require_role(member, AccountMembership.Role.DEVELOPER)
    return project


def _source_dict(source):
    return {
        "id": str(source.pk), "name": source.name, "provider": source.provider,
        "routing": source.routing, "reference_path": source.reference_path,
        "is_active": source.is_active, "created_at": source.created_at,
    }


class IncomingSourcesView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = _project(request, project_id)
        return Response({
            "sources": [
                _source_dict(src) for src in IncomingSource.objects.filter(project=project)
            ],
            "ingest_path": "/ingest/v1/<source_id>/",
        })

    @extend_schema(request=SourceInput, responses={201: dict})
    def post(self, request, project_id):
        project = _project(request, project_id, write=True)
        serializer = SourceInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data.copy()
        secret = data.pop("signing_secret", "") or new_source_secret()
        active = not (data["provider"] == "stripe" and
                      not serializer.validated_data.get("signing_secret"))
        source = IncomingSource.objects.create(
            project=project, signing_secret=secret, is_active=active, **data,
        )
        result = _source_dict(source)
        if source.provider == "custom":
            result["signing_secret"] = source.get_signing_secret()
        return Response(result, status=status.HTTP_201_CREATED)


class IncomingSourceSecretView(ControlPlaneAuthenticatedView):
    @extend_schema(request=SourceSecretInput, responses={200: dict})
    def post(self, request, project_id, source_id):
        project = _project(request, project_id, write=True)
        source = get_object_or_404(IncomingSource, pk=source_id, project=project)
        if source.provider == "custom":
            raise ValidationError("Custom source secrets cannot be replaced here.")
        serializer = SourceSecretInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        secret = serializer.validated_data["signing_secret"]
        if source.provider == "stripe" and not secret.startswith("whsec_"):
            raise ValidationError("Stripe secrets must start with whsec_.")
        source.signing_secret = secret
        source.is_active = True
        source.save(update_fields=["signing_secret", "is_active", "updated_at"])
        return Response({"updated": True})


class IncomingRoutesView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = _project(request, project_id)
        return Response({"routes": [
            {
                "id": str(route.pk), "source": str(route.source_id),
                "endpoint": str(route.endpoint_id), "event_pattern": route.event_pattern,
                "match_path": route.match_path, "match_value": route.match_value,
                "is_active": route.is_active,
            } for route in EventRoute.objects.filter(source__project=project)
        ]})

    @extend_schema(request=RouteInput, responses={201: dict})
    def post(self, request, project_id):
        project = _project(request, project_id, write=True)
        serializer = RouteInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        source = get_object_or_404(
            IncomingSource, pk=data["source"], project=project, routing="rules",
        )
        endpoint = get_object_or_404(
            Endpoint, pk=data["endpoint"], project=project, is_active=True,
        )
        try:
            with transaction.atomic():
                route = EventRoute.objects.create(
                    source=source, endpoint=endpoint,
                    event_pattern=data["event_pattern"],
                    match_path=data.get("match_path", ""),
                    match_value=data.get("match_value", ""),
                )
        except IntegrityError:
            raise ValidationError("This route already exists.") from None
        return Response({"id": str(route.pk)}, status=status.HTTP_201_CREATED)


class IncomingBindingsView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = _project(request, project_id)
        return Response({"bindings": [
            {"id": str(binding.pk), "source": str(binding.source_id),
             "endpoint": str(binding.endpoint_id), "reference": binding.reference}
            for binding in ReferenceBinding.objects.filter(source__project=project)
        ]})

    @extend_schema(request=BindingInput, responses={201: dict})
    def post(self, request, project_id):
        project = _project(request, project_id, write=True)
        serializer = BindingInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        source = get_object_or_404(
            IncomingSource, pk=data["source"], project=project, routing="reference",
        )
        endpoint = get_object_or_404(
            Endpoint, pk=data["endpoint"], project=project, is_active=True,
        )
        with transaction.atomic():
            binding, created = ReferenceBinding.objects.get_or_create(
                source=source, reference=data["reference"], defaults={"endpoint": endpoint},
            )
            if binding.endpoint_id != endpoint.pk:
                return Response(
                    {"detail": "Reference already assigned to another endpoint."},
                    status=status.HTTP_409_CONFLICT,
                )
        return Response({"id": str(binding.pk), "created": created},
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class IncomingRegistrationKeysView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = _project(request, project_id)
        return Response({"keys": [
            {"id": str(key.pk), "source": str(key.source_id),
             "endpoint": str(key.endpoint_id), "name": key.name,
             "masked_key": key.masked_key, "expires_at": key.expires_at,
             "is_active": key.is_active}
            for key in ReferenceRegistrationKey.objects.filter(source__project=project)
        ]})

    @extend_schema(request=RegistrationInput, responses={201: dict})
    def post(self, request, project_id):
        from datetime import timedelta
        from django.utils import timezone

        project = _project(request, project_id, write=True)
        serializer = RegistrationInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        source = get_object_or_404(
            IncomingSource, pk=data["source"], project=project, routing="reference",
        )
        endpoint = get_object_or_404(
            Endpoint, pk=data["endpoint"], project=project, is_active=True,
        )
        key, raw = ReferenceRegistrationKey.issue(
            source=source, endpoint=endpoint, name=data["name"],
            expires_at=timezone.now() + timedelta(days=data["expires_days"]),
        )
        return Response({"id": str(key.pk), "key": raw}, status=status.HTTP_201_CREATED)


class IncomingRegistrationRevokeView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={200: dict})
    def post(self, request, project_id, key_id):
        project = _project(request, project_id, write=True)
        key = get_object_or_404(
            ReferenceRegistrationKey, pk=key_id, source__project=project,
        )
        key.is_active = False
        key.save(update_fields=["is_active"])
        return Response({"revoked": True})
