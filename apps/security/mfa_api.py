"""Short-lived, one-time MFA challenges for the Next.js Control API.

Email proof alone never issues privileged access. Only a successfully verified
TOTP or recovery code may produce an MFA-verified ControlToken.
"""

import secrets

from django.contrib.auth import get_user_model
from django.core.cache import cache
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.controlplane.base import _auth_payload, _issue_control_token
from apps.security.mfa import check_code, has_mfa, start_enrollment
from apps.security.passwordless import digest, require_secure_transport

CHALLENGE_SECONDS = 600
MAX_MFA_ATTEMPTS = 5


class MFAStartSerializer(serializers.Serializer):
    challenge = serializers.CharField(min_length=32, max_length=128)


class MFACompleteSerializer(MFAStartSerializer):
    code = serializers.CharField(min_length=6, max_length=32)


def _cache_key(challenge):
    return "control:mfa-api:" + digest("control-mfa:" + challenge)


def issue_api_challenge(user):
    """Return bearer proof usable only for the MFA endpoints, never as an API token."""
    challenge = secrets.token_urlsafe(32)
    cache.set(_cache_key(challenge), str(user.pk), timeout=CHALLENGE_SECONDS)
    return challenge


def _challenge_user(challenge):
    key = _cache_key(challenge)
    user_id = cache.get(key)
    if not user_id:
        raise ValidationError("MFA challenge is invalid or expired.")
    attempts_key = key + ":attempts"
    if cache.get(attempts_key, 0) >= MAX_MFA_ATTEMPTS:
        cache.delete(key)
        raise ValidationError("Too many attempts. Sign in again.")
    user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if user is None:
        cache.delete(key)
        raise ValidationError("MFA challenge is invalid or expired.")
    return user, key, attempts_key


class MFAEnrollmentStartView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "control_auth"

    @extend_schema(request=MFAStartSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        require_secure_transport(request._request)
        serializer = MFAStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user, key, _ = _challenge_user(serializer.validated_data["challenge"])
        if has_mfa(user):
            raise ValidationError(
                "MFA is already configured; enter your authenticator code."
            )
        # Bound repeated enrollment resets even for a valid email-proof challenge.
        counter_key = key + ":enrollments"
        if (
            not cache.add(counter_key, 1, timeout=CHALLENGE_SECONDS)
            and cache.incr(counter_key) > 3
        ):
            raise ValidationError("Too many enrollment attempts. Sign in again.")
        uri, secret = start_enrollment(user)
        return Response({"uri": uri, "secret": secret})


class MFACompleteView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "control_auth"

    @extend_schema(request=MFACompleteSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        require_secure_transport(request._request)
        serializer = MFACompleteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user, key, attempts_key = _challenge_user(data["challenge"])
        if (
            not cache.add(attempts_key, 1, timeout=CHALLENGE_SECONDS)
            and cache.incr(attempts_key) > MAX_MFA_ATTEMPTS
        ):
            cache.delete(key)
            raise ValidationError("Too many attempts. Sign in again.")
        enrolling = not has_mfa(user)
        recovery_codes = check_code(user, data["code"], enrolling=enrolling)
        # The second factor has been verified; issue a privileged, MFA-bound token.
        token, raw = _issue_control_token(user, mfa_verified=True)
        cache.delete(key)
        cache.delete(attempts_key)
        response = _auth_payload(user, token, raw)
        if enrolling:
            response["recovery_codes"] = recovery_codes
        return Response(response, status=status.HTTP_200_OK)
