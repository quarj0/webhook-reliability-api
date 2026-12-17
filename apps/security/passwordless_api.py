"""Public passwordless Control API; no password-based account endpoints."""

from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.controlplane.base import User
from apps.controlplane.models import AccountMembership
from apps.controlplane.serializers import (
    AuthTokenResponseSerializer,
    EmailCodeStartResponseSerializer,
    EmailCodeStartSerializer,
    EmailCodeVerifySerializer,
)
from apps.controlplane.views import _auth_payload, _issue_control_token
from apps.security.mfa import has_mfa
from apps.security.mfa_api import _issue_deferred_session, challenge_payload
from apps.security.mfa_policy import deferred_enrollment
from apps.security.passwordless import (
    consume_code,
    issue_code,
    issue_login_code,
    registered_user,
    require_secure_transport,
    verified_user,
)


class EmailCodeStartView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = EmailCodeStartSerializer
    throttle_scope = "control_auth"

    @extend_schema(
        request=EmailCodeStartSerializer,
        responses={
            200: EmailCodeStartResponseSerializer,
            400: OpenApiTypes.OBJECT,
            503: OpenApiTypes.OBJECT,
        },
        description="Send a short-lived, single-use email verification code.",
    )
    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            workspace_name = serializer.validated_data.get("workspace_name", "")
            if workspace_name:
                challenge = issue_code(
                    email=serializer.validated_data["email"],
                    workspace_name=workspace_name,
                    request=request._request,
                ).pk
            else:
                challenge = issue_login_code(
                    email=serializer.validated_data["email"],
                    request=request._request,
                )
        except ImproperlyConfigured:
            return Response(
                {"detail": "Email verification is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({"challenge": str(challenge), "expires_in": 600})


class EmailCodeVerifyView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = EmailCodeVerifySerializer
    throttle_scope = "control_auth"

    @extend_schema(
        request=EmailCodeVerifySerializer,
        responses={
            200: AuthTokenResponseSerializer,
            400: OpenApiTypes.OBJECT,
            202: OpenApiTypes.OBJECT,
            403: OpenApiTypes.OBJECT,
        },
        description=(
            "Verify a one-time email code. Owners/admins must finish "
            "MFA in the secure browser dashboard before receiving API tokens."
        ),
    )
    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        require_secure_transport(request._request)
        challenge = consume_code(
            challenge_id=serializer.validated_data["challenge"],
            code=serializer.validated_data["code"].upper(),
        )
        with transaction.atomic():
            if challenge.workspace_name:
                user = verified_user(
                    email=challenge.email, workspace_name=challenge.workspace_name
                )
            else:
                user = registered_user(challenge.email)
                if user is None:
                    raise ValidationError("Invalid or expired code.")
            # Recheck the verified address while holding the same user lock used
            # by a primary email change. A consumed old-address code cannot issue
            # a token after that change commits.
            user = User.objects.select_for_update().filter(
                pk=user.pk, is_active=True, username__iexact=challenge.email,
                email__iexact=challenge.email,
            ).first()
            if user is None:
                raise ValidationError("Invalid or expired code.")
            # Never bypass privileged MFA by issuing a long-lived API token from
            # proof of email alone. Privileged members must enroll/verify in browser.
            privileged = (
                has_mfa(user)
                or AccountMembership.objects.filter(
                    user=user,
                    is_active=True,
                    role__in=[AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN],
                ).exists()
            )
            if privileged:
                # Preserve the legacy 403 contract for existing API clients.
                # The Next.js client explicitly opts into a bounded MFA challenge.
                if request.headers.get("X-Hookstride-MFA-Flow") == "next":
                    if deferred_enrollment(user):
                        return Response(_issue_deferred_session(user, request=request))
                    return Response(
                        challenge_payload(user),
                        status=status.HTTP_202_ACCEPTED,
                    )
                return Response(
                    {"detail": "Complete MFA through the secure dashboard."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            token, raw = _issue_control_token(user, request=request)
            return Response(_auth_payload(user, token, raw))
