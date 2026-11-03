"""Authenticated account security operations for the Next.js workspace.

Enrolled TOTP secrets and existing recovery codes are never returned.
"""

from django.db import transaction
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.controlplane.base import ControlPlaneAuthenticatedView, _issue_control_token
from apps.controlplane.models import AccountMembership, WorkspaceAuditEvent
from apps.security.mfa import has_mfa, rotate_recovery_codes


class AuthenticatorStatusView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(
            {
                "enabled": has_mfa(request.user),
                "email": request.user.email,
            }
        )


class ManagementTokenIssueView(ControlPlaneAuthenticatedView):
    """Issue a separate short-lived management token only after verified MFA."""

    throttle_scope = "control_auth"

    @extend_schema(request=None, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        if getattr(request.auth, "mfa_verified_at", None) is None or not has_mfa(
            request.user
        ):
            raise PermissionDenied("Complete MFA before generating a management token.")
        token, raw_token = _issue_control_token(
            request.user,
            name="Management API access",
            mfa_verified=True,
        )
        response = Response(
            {
                "token": raw_token,
                "expires_at": token.expires_at,
            },
            status=status.HTTP_201_CREATED,
        )
        response["Cache-Control"] = "no-store"
        return response


class RecoveryCodeRotationInput(serializers.Serializer):
    code = serializers.CharField(min_length=6, max_length=32, trim_whitespace=True)


class RecoveryCodeRotationView(ControlPlaneAuthenticatedView):
    """Rotate recovery codes only with an MFA-verified token and a fresh factor."""

    throttle_scope = "mfa_rotation"
    throttle_classes = [ScopedRateThrottle]

    @extend_schema(
        request=RecoveryCodeRotationInput, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request):
        if (
            not has_mfa(request.user)
            or getattr(request.auth, "mfa_verified_at", None) is None
        ):
            raise PermissionDenied("Complete MFA before managing recovery codes.")
        serializer = RecoveryCodeRotationInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            codes = rotate_recovery_codes(
                request.user, serializer.validated_data["code"]
            )
            accounts = (
                AccountMembership.objects.filter(user=request.user, is_active=True)
                .values_list("account_id", flat=True)
                .distinct()
            )
            for account_id in accounts:
                WorkspaceAuditEvent.objects.create(
                    account_id=account_id,
                    actor=request.user,
                    action="mfa.recovery_codes_rotated",
                    subject=str(request.user.pk),
                )
        response = Response({"recovery_codes": codes, "count": len(codes)})
        response["Cache-Control"] = "no-store"
        return response
