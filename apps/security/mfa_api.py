"""Short-lived, one-time MFA challenges for the Next.js Control API.

Only a verified TOTP or recovery code issues an MFA-verified ControlToken.
Eligible customers may choose a short-lived dashboard session without MFA.
"""

import secrets

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.controlplane.base import (
    ControlPlaneAuthenticatedView,
    _auth_payload,
    _issue_control_token,
)
from apps.controlplane.models import ControlToken, UserMFA
from apps.security.mfa import check_code, has_mfa, sign_in_identity_stamp, start_enrollment
from apps.security.mfa_policy import authenticator_optional
from apps.security.passwordless import digest, require_secure_transport

CHALLENGE_SECONDS = 600
MAX_MFA_ATTEMPTS = 5


class MFAStartSerializer(serializers.Serializer):
    challenge = serializers.CharField(min_length=32, max_length=128)


class MFACompleteSerializer(MFAStartSerializer):
    code = serializers.CharField(min_length=6, max_length=32)


def _cache_key(challenge):
    return "control:mfa-api:" + digest("control-mfa:" + challenge)


def _identity_binding(user):
    return {"user": str(user.pk), "identity": sign_in_identity_stamp(user)}


def _challenge_current(user, key):
    return cache.get(key) == _identity_binding(user)


def issue_api_challenge(user):
    """Return bearer proof usable only for the MFA endpoints, never as an API token."""
    challenge = secrets.token_urlsafe(32)
    cache.set(_cache_key(challenge), _identity_binding(user), timeout=CHALLENGE_SECONDS)
    return challenge


def challenge_payload(user):
    enrolling = not has_mfa(user)
    return {
        "requires_mfa": True,
        "enrollment_required": enrolling,
        "can_skip_enrollment": enrolling and authenticator_optional(user),
        "challenge": issue_api_challenge(user),
        "expires_in": CHALLENGE_SECONDS,
    }


def _issue_deferred_session(user, *, request=None):
    token, raw = _issue_control_token(user, dashboard_without_mfa=True, request=request)
    return _auth_payload(user, token, raw)


def _store_preference(user):
    UserMFA.objects.update_or_create(user=user, defaults={
        "encrypted_secret": "",
        "confirmed_at": None,
        "last_counter": -1,
        "recovery_digests": [],
        "enrollment_deferred": True,
    })


def _challenge_user(challenge):
    key = _cache_key(challenge)
    binding = cache.get(key)
    if not isinstance(binding, dict) or not binding.get("user"):
        raise ValidationError("MFA challenge is invalid or expired.")
    attempts_key = key + ":attempts"
    if cache.get(attempts_key, 0) >= MAX_MFA_ATTEMPTS:
        cache.delete(key)
        raise ValidationError("Too many attempts. Sign in again.")
    user = get_user_model().objects.filter(pk=binding["user"], is_active=True).first()
    if user is None or not _challenge_current(user, key):
        cache.delete(key)
        raise ValidationError("MFA challenge is invalid or expired.")
    return user, key, attempts_key


class MFAEnrollmentStartView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "control_auth"

    @extend_schema(request=MFAStartSerializer, responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        require_secure_transport(request._request)
        serializer = MFAStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user, key, _ = _challenge_user(serializer.validated_data["challenge"])
        user = get_user_model().objects.select_for_update().get(pk=user.pk)
        if not user.is_active or not _challenge_current(user, key):
            raise ValidationError("MFA challenge is invalid or expired.")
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
    @transaction.atomic
    def post(self, request):
        require_secure_transport(request._request)
        serializer = MFACompleteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user, key, attempts_key = _challenge_user(data["challenge"])
        user = get_user_model().objects.select_for_update().get(pk=user.pk)
        if not user.is_active or not _challenge_current(user, key):
            raise ValidationError("MFA challenge is invalid or expired.")
        if (
            not cache.add(attempts_key, 1, timeout=CHALLENGE_SECONDS)
            and cache.incr(attempts_key) > MAX_MFA_ATTEMPTS
        ):
            cache.delete(key)
            raise ValidationError("Too many attempts. Sign in again.")
        enrolling = not has_mfa(user)
        recovery_codes = check_code(user, data["code"], enrolling=enrolling)
        if enrolling:
            ControlToken.objects.filter(
                user=user, is_active=True, mfa_verified_at__isnull=True,
            ).update(is_active=False, revoked_at=timezone.now())
        # The second factor has been verified; issue a privileged, MFA-bound token.
        token, raw = _issue_control_token(user, mfa_verified=True, request=request)
        cache.delete(key)
        cache.delete(attempts_key)
        response = _auth_payload(user, token, raw)
        if enrolling:
            response["recovery_codes"] = recovery_codes
        return Response(response, status=status.HTTP_200_OK)


class MFAEnrollmentDeferView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "control_auth"

    @extend_schema(request=MFAStartSerializer, responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        require_secure_transport(request._request)
        serializer = MFAStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user, key, attempts_key = _challenge_user(serializer.validated_data["challenge"])
        user = get_user_model().objects.select_for_update().get(pk=user.pk)
        if (
            not user.is_active or not _challenge_current(user, key)
            or not authenticator_optional(user) or has_mfa(user)
        ):
            raise ValidationError("Authenticator setup cannot be skipped for this account.")
        _store_preference(user)
        response = _issue_deferred_session(user, request=request)
        cache.delete_many([key, attempts_key, key + ":enrollments"])
        return Response(response)


class MFASettingsStartView(ControlPlaneAuthenticatedView):
    throttle_scope = "control_auth"

    @extend_schema(request=None, responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        require_secure_transport(request._request)
        user = get_user_model().objects.select_for_update().filter(
            pk=request.user.pk, is_active=True,
        ).first()
        session = ControlToken.objects.select_for_update().filter(
            pk=request.auth.pk, user=user, name="Dashboard session", is_active=True,
            revoked_at__isnull=True, expires_at__gt=timezone.now(),
        ).first() if user is not None else None
        if session is None or has_mfa(user):
            raise ValidationError("Sign into the dashboard to start authenticator enrollment.")
        return Response(challenge_payload(user))


class MFADisableInput(serializers.Serializer):
    code = serializers.CharField(min_length=6, max_length=32)


class MFASettingsDisableView(ControlPlaneAuthenticatedView):
    throttle_scope = "mfa_rotation"
    throttle_classes = [ScopedRateThrottle]

    @extend_schema(request=MFADisableInput, responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        require_secure_transport(request._request)
        data = MFADisableInput(data=request.data)
        data.is_valid(raise_exception=True)
        user = get_user_model().objects.select_for_update().get(pk=request.user.pk)
        if (
            not user.is_active or not authenticator_optional(user)
            or request.auth.name != "Dashboard session" or not request.auth.mfa_verified_at
            or not ControlToken.objects.filter(pk=request.auth.pk, is_active=True).exists()
        ):
            raise ValidationError("Sign in with your authenticator before turning it off.")
        check_code(user, data.validated_data["code"])
        _store_preference(user)
        ControlToken.objects.filter(user=user, is_active=True).update(
            is_active=False, revoked_at=timezone.now(),
        )
        return Response(_issue_deferred_session(user, request=request))
