"""Public passwordless Control API; no password-based account endpoints."""

from django.contrib.auth import login
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .mfa import has_mfa
from .models import AccountMembership
from .passwordless import consume_code, issue_code, require_secure_transport, verified_user
from .serializers import AuthTokenResponseSerializer
from .views import _auth_payload, _issue_control_token


class EmailCodeStartView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "control_auth"

    def post(self, request):
        email = request.data.get("email", "")
        if not isinstance(email, str) or len(email) > 150 or "@" not in email:
            raise ValidationError({"email": "Enter a valid email address."})
        workspace = request.data.get("workspace_name", "")
        if not isinstance(workspace, str):
            raise ValidationError({"workspace_name": "Enter a valid workspace name."})
        try:
            challenge = issue_code(
                email=email, workspace_name=workspace, request=request._request
            )
        except ImproperlyConfigured:
            return Response(
                {"detail": "Email verification is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({"challenge": str(challenge.pk), "expires_in": 600})


class EmailCodeVerifyView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        challenge_id = request.data.get("challenge", "")
        code = request.data.get("code", "")
        if not isinstance(code, str) or not isinstance(challenge_id, str):
            raise ValidationError({"code": "Invalid verification code."})
        require_secure_transport(request._request)
        challenge = consume_code(challenge_id=challenge_id, code=code.upper())
        user = verified_user(email=challenge.email, workspace_name=challenge.workspace_name)
        # Never bypass privileged MFA by issuing a long-lived API token from
        # proof of email alone. Privileged members must enroll/verify in browser.
        if has_mfa(user) or AccountMembership.objects.filter(
            user=user, is_active=True,
            role__in=[AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN],
        ).exists():
            return Response(
                {"detail": "Complete MFA through the secure dashboard."},
                status=status.HTTP_403_FORBIDDEN,
            )
        token, raw = _issue_control_token(user)
        return Response(_auth_payload(user, token, raw))


# Backward-compatible route names, but old password payloads are rejected.
RegisterView = EmailCodeStartView
LoginView = EmailCodeStartView
