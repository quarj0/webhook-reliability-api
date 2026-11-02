"""Read-only account authenticator status for the authenticated Next.js workspace.

No TOTP secret or recovery codes are returned. Enrollment and recovery remain
behind their existing verification workflows.
"""
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.security.mfa import has_mfa


class AuthenticatorStatusView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response({
            "enabled": has_mfa(request.user),
            "email": request.user.email,
        })
