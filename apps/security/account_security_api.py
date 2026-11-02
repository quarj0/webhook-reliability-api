"""Read-only account authenticator status for the authenticated Next.js workspace.

No TOTP secret or recovery codes are returned. Enrollment and recovery remain
behind their existing verification workflows.
"""
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView, _issue_control_token
from apps.security.mfa import has_mfa


class AuthenticatorStatusView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response({
            "enabled": has_mfa(request.user),
            "email": request.user.email,
        })


class ManagementTokenIssueView(ControlPlaneAuthenticatedView):
    """Issue a separate short-lived management token only after verified MFA."""

    throttle_scope = "control_auth"

    @extend_schema(request=None, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        if getattr(request.auth, "mfa_verified_at", None) is None or not has_mfa(request.user):
            raise PermissionDenied("Complete MFA before generating a management token.")
        token, raw_token = _issue_control_token(
            request.user, name="Management API access", mfa_verified=True,
        )
        response = Response({
            "token": raw_token,
            "expires_at": token.expires_at,
        }, status=status.HTTP_201_CREATED)
        response["Cache-Control"] = "no-store"
        return response
