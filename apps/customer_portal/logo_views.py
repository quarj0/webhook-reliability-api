"""Merchant-only, workspace-scoped raster branding and protected customer reads."""

import uuid

from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, NotFound, PermissionDenied
from rest_framework.parsers import BaseParser
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from .logo_images import MAX_LOGO_BYTES, InvalidLogo, canonical_logo
from .models import PortalConfig, PortalLogo
from .views import MerchantView, PortalView, audit, authenticate, merchant, white_label_available


class LogoTooLarge(APIException):
    status_code = 413
    default_detail = "Logo upload must be at most 256 KiB."


class RawLogoParser(BaseParser):
    media_type = "application/octet-stream"

    def parse(self, stream, media_type=None, parser_context=None):
        value = stream.read(MAX_LOGO_BYTES + 1)
        if len(value) > MAX_LOGO_BYTES:
            raise LogoTooLarge()
        return value


class PNGLogoParser(RawLogoParser):
    media_type = "image/png"


class JPEGLogoParser(RawLogoParser):
    media_type = "image/jpeg"


def require_paid_branding(project):
    if not white_label_available(project):
        raise PermissionDenied(
            {
                "detail": "White-label branding requires an active paid plan.",
                "code": "PLAN_FEATURE_REQUIRED",
                "feature": "white_label_portal",
            }
        )


def logo_data(row):
    return {
        "logo_revision": str(row.revision),
        "width": row.width,
        "height": row.height,
        "content_type": "image/png",
    }


def logo_response(project, revision):
    # The revision is only a version fence; it can never select another
    # workspace. Authorization checks run again before each protected read.
    if not white_label_available(project):
        raise NotFound()
    row = get_object_or_404(PortalLogo, account_id=project.account_id, revision=revision)
    response = HttpResponse(bytes(row.png), content_type="image/png")
    response["Content-Disposition"] = 'inline; filename="logo.png"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


class MerchantLogoWriteThrottle(UserRateThrottle):
    scope = "portal_logo_write"
    rate = "12/min"


class MerchantLogoView(MerchantView):
    throttle_classes = [MerchantLogoWriteThrottle]
    parser_classes = [RawLogoParser, PNGLogoParser, JPEGLogoParser]

    @extend_schema(
        request={
            "application/octet-stream": OpenApiTypes.BINARY,
            "image/png": OpenApiTypes.BINARY,
            "image/jpeg": OpenApiTypes.BINARY,
        },
        responses={200: dict, 400: dict, 403: dict, 413: dict, 415: dict},
    )
    @transaction.atomic
    def put(self, request, project_id):
        project, token = merchant(request, project_id)
        get_object_or_404(PortalConfig, project=project)
        require_paid_branding(project)
        try:
            canonical, width, height = canonical_logo(request.data)
        except InvalidLogo as exc:
            raise serializers.ValidationError({"logo": str(exc)}) from None
        # Merchant already locks the account, serializing logo replacements
        # across projects with ordinary commercial plan updates.
        # Check entitlement again after bounded decoding.
        require_paid_branding(project)
        existing = PortalLogo.objects.filter(account_id=project.account_id).first()
        if existing and bytes(existing.png) == canonical:
            return Response(logo_data(existing))
        row, _ = PortalLogo.objects.update_or_create(
            account_id=project.account_id,
            defaults={
                "revision": uuid.uuid4(),
                "png": canonical,
                "width": width,
                "height": height,
            },
        )
        audit(project, token, "logo.updated", project.pk, revision=str(row.revision))
        return Response(logo_data(row))

    @extend_schema(responses={204: None})
    @transaction.atomic
    def delete(self, request, project_id):
        project, token = merchant(request, project_id)
        get_object_or_404(PortalConfig, project=project)
        # Free owners may remove suppressed branding, never read or replace it.
        row = PortalLogo.objects.filter(account_id=project.account_id).first()
        if row:
            revision = str(row.revision)
            row.delete()
            audit(project, token, "logo.deleted", project.pk, revision=revision)
        return Response(status=204)


class MerchantLogoVersionView(MerchantView):
    @extend_schema(responses={(200, "image/png"): OpenApiTypes.BINARY})
    @transaction.atomic
    def get(self, request, project_id, revision):
        project, _ = merchant(request, project_id)
        get_object_or_404(PortalConfig, project=project)
        return logo_response(project, revision)


class PortalLogoVersionView(PortalView):
    @extend_schema(responses={(200, "image/png"): OpenApiTypes.BINARY})
    @transaction.atomic
    def get(self, request, revision):
        project, _, _, _, _ = authenticate(request)
        return logo_response(project, revision)
