"""Google OIDC sign-in for the separate Next.js client.

Next.js performs an OAuth authorization-code + PKCE flow and sends the Google
ID token plus its one-time nonce to this backend. The token is verified with
Google's pinned JWKS, exact audience and nonce before any account is accessed.
"""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.controlplane.base import _auth_payload, _issue_control_token
from apps.controlplane.models import AccountMembership, ControlToken, OAuthIdentity
from apps.security.google_oidc import verify_id_token
from apps.security.mfa import has_mfa
from apps.security.mfa_api import _issue_deferred_session, challenge_payload
from apps.security.mfa_policy import deferred_enrollment
from apps.security.passwordless import (
    email_address,
    registered_user,
    require_secure_transport,
    verified_user,
)


class GoogleTokenSerializer(serializers.Serializer):
    id_token = serializers.CharField(
        min_length=100, max_length=16000, trim_whitespace=False
    )
    nonce = serializers.CharField(min_length=32, max_length=128)
    signup = serializers.BooleanField(default=False, required=False)


class GoogleTokenView(APIView):
    """Exchange a verified Google login for the same MFA-bound Control API session."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "control_auth"
    serializer_class = GoogleTokenSerializer

    @extend_schema(
        request=GoogleTokenSerializer,
        responses={200: OpenApiTypes.OBJECT, 202: OpenApiTypes.OBJECT},
        description="Verify a Google OIDC ID token; privileged users must complete MFA.",
    )
    def post(self, request):
        require_secure_transport(request._request)
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        client_id = getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "")
        if not client_id or not getattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", ""):
            raise ValidationError("Google sign-in is not configured.")
        claims = verify_id_token(
            serializer.validated_data["id_token"],
            audience=client_id,
            nonce=serializer.validated_data["nonce"],
        )
        signup = serializer.validated_data["signup"]
        if not signup and registered_user(claims["email"]) is None:
            raise ValidationError(
                {
                    "detail": (
                        "This email isn't associated with a Hookstride account. "
                        "Create an account first."
                    )
                }
            )
        with transaction.atomic():
            user = verified_user(
                email=claims["email"],
                google_subject=claims["sub"],
                google_name=claims.get("name", ""),
                create_workspace=signup,
            )
            address = email_address(claims["email"])
            user = get_user_model().objects.select_for_update().filter(
                pk=user.pk, is_active=True, email__iexact=address, username__iexact=address,
            ).first()
            identity = OAuthIdentity.objects.select_for_update().filter(
                provider="google", subject=claims["sub"], user=user,
            ).first() if user is not None else None
            if identity is None:
                raise ValidationError("Google account authorization changed. Sign in again.")
            privileged = (
                has_mfa(user)
                or AccountMembership.objects.filter(
                    user=user, is_active=True,
                    role__in=[AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN],
                ).exists()
            )
            if privileged:
                if (
                    request.headers.get("X-Hookstride-MFA-Flow") == "next"
                    and deferred_enrollment(user)
                ):
                    return Response(_issue_deferred_session(
                        user, request=request, login_method=ControlToken.LoginMethod.GOOGLE,
                    ))
                return Response(
                    challenge_payload(
                        user, login_method=ControlToken.LoginMethod.GOOGLE,
                        google_identity=identity,
                    ),
                    status=status.HTTP_202_ACCEPTED,
                )
            token, raw = _issue_control_token(
                user, request=request, login_method=ControlToken.LoginMethod.GOOGLE,
            )
            return Response(_auth_payload(user, token, raw))
