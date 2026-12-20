"""Authenticated account security operations for the Next.js workspace.

Enrolled TOTP secrets and existing recovery codes are never returned.
"""

from datetime import timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken, WorkspaceAuditEvent
from apps.security.mfa import has_mfa, rotate_recovery_codes
from apps.security.mfa_policy import authenticator_optional


class AuthenticatorStatusView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        enabled = has_mfa(request.user)
        dashboard = request.auth.name == "Dashboard session"
        verified = request.auth.mfa_verified_at is not None
        response = Response({
            "enabled": enabled,
            "email": request.user.email,
            "can_enable": dashboard and not enabled,
            "can_disable": (
                dashboard and enabled and verified and authenticator_optional(request.user)
            ),
            "can_rotate": dashboard and enabled and verified,
        })
        response["Cache-Control"] = "no-store"
        return response


MANAGEMENT_PREFIX = "Management API access"


class ManagementTokenInput(serializers.Serializer):
    label = serializers.CharField(max_length=80, required=False, allow_blank=True)
    expires_days = serializers.IntegerField(min_value=1, max_value=365, default=30)

    def validate_label(self, value):
        label = value.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in label):
            raise serializers.ValidationError("Use a printable label.")
        return label


def _require_verified_mfa(request):
    if getattr(request.auth, "mfa_verified_at", None) is None or not has_mfa(request.user):
        raise PermissionDenied("Complete MFA before managing tokens.")


def _owned_tokens(request):
    return ControlToken.objects.filter(
        user=request.user, name__startswith=MANAGEMENT_PREFIX,
    )


def _summary(token):
    now = timezone.now()
    state = ("revoked" if not token.is_active or token.revoked_at
             else "expired" if token.expires_at <= now else "active")
    label = token.name.removeprefix(MANAGEMENT_PREFIX).removeprefix(" · ")
    return {
        "id": str(token.pk), "name": label or "Unlabelled management token",
        "masked_token": token.masked_token, "created_at": token.created_at,
        "last_used_at": token.last_used_at, "expires_at": token.expires_at,
        "revoked_at": token.revoked_at, "status": state,
    }


class ManagementTokenIssueView(ControlPlaneAuthenticatedView):
    """Issue an account-wide token; never reveal its raw value again."""

    throttle_scope = "control_auth"

    @extend_schema(request=ManagementTokenInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        _require_verified_mfa(request)
        serializer = ManagementTokenInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        label = serializer.validated_data.get("label", "")
        name = MANAGEMENT_PREFIX + (" · " + label if label else "")
        token, raw = ControlToken.issue(
            user=request.user, name=name,
            expires_at=timezone.now() + timedelta(days=serializer.validated_data["expires_days"]),
            mfa_verified=True,
        )
        response = Response({
            "token": raw, "expires_at": token.expires_at, "credential": _summary(token),
        }, status=status.HTTP_201_CREATED)
        response["Cache-Control"] = "no-store"
        return response


class ManagementTokenListQuery(serializers.Serializer):
    page = serializers.IntegerField(min_value=1, max_value=10000, default=1)
    page_size = serializers.IntegerField(min_value=1, max_value=100, default=50)


class ManagementTokenListView(ControlPlaneAuthenticatedView):
    """List only this user's management tokens, never raw secrets."""

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        _require_verified_mfa(request)
        query = ManagementTokenListQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        page = query.validated_data["page"]
        page_size = query.validated_data["page_size"]
        offset = (page - 1) * page_size
        tokens = list(
            _owned_tokens(request).order_by("-created_at", "-pk")[
                offset : offset + page_size + 1
            ]
        )
        has_more = len(tokens) > page_size
        response = Response({
            "tokens": [_summary(token) for token in tokens[:page_size]],
            "has_more": has_more,
            "next_page": page + 1 if has_more else None,
        })
        response["Cache-Control"] = "private, no-store"
        return response


class ManagementTokenRevokeView(ControlPlaneAuthenticatedView):
    """Revoke a token immediately without removing its audit history."""

    @extend_schema(request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, token_id):
        _require_verified_mfa(request)
        token = get_object_or_404(_owned_tokens(request), pk=token_id)
        if token.is_active and token.revoked_at is None:
            token.revoke()
        response = Response({"credential": _summary(token)})
        response["Cache-Control"] = "private, no-store"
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
