"""Short-lived, one-time MFA challenges for the Next.js Control API.

Only a verified TOTP or recovery code issues an MFA-verified ControlToken.
Eligible customers may choose a short-lived dashboard session without MFA.
"""

import secrets
from uuid import UUID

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
    REGULAR_LOGIN_METHODS,
    ControlPlaneAuthenticatedView,
    _auth_payload,
    _issue_control_token,
)
from apps.controlplane.models import ControlToken, OAuthIdentity, UserMFA
from apps.security.mfa import check_code, has_mfa, start_enrollment
from apps.security.mfa_policy import authenticator_optional, authenticator_removable
from apps.security.models import RecoveryPasskey, RecoveryPasskeyChallenge
from apps.security.passwordless import digest, require_secure_transport
from apps.security.recovery_generation import api_challenge_current, bind_api_challenge

CHALLENGE_SECONDS = 600
MAX_MFA_ATTEMPTS = 5
SETTINGS_CHALLENGE_PREFIX = "mfa-settings."
SETTINGS_CACHE_PREFIX = "control:mfa-settings-api:"
GOOGLE_CHALLENGE_PREFIX = "mfa-google."
GOOGLE_CACHE_PREFIX = "control:mfa-google-api:"
PRIMARY_CHALLENGE_PREFIX = "mfa-primary."
PRIMARY_CACHE_PREFIX = "control:mfa-primary-api:"


def _mfa_generation_key(user):
    return "control:mfa-generation:" + str(user.pk)


def _confirmed_generation(user):
    confirmed = UserMFA.objects.filter(user=user).values_list("confirmed_at", flat=True).first()
    return confirmed.isoformat() if confirmed else "unenrolled"


def _bind_mfa_generation(key, user):
    generation_key = _mfa_generation_key(user)
    cache.add(generation_key, secrets.token_urlsafe(32), timeout=CHALLENGE_SECONDS * 2)
    current = cache.get(generation_key)
    if not isinstance(current, str) or not current:
        raise ValidationError("MFA challenge could not be started. Sign in again.")
    cache.touch(generation_key, timeout=CHALLENGE_SECONDS * 2)
    cache.set(key + ":mfa_generation", [current, _confirmed_generation(user)],
              timeout=CHALLENGE_SECONDS)


def _mfa_generation_current(key, user):
    current = cache.get(_mfa_generation_key(user))
    return bool(isinstance(current, str) and current and
                cache.get(key + ":mfa_generation") == [current, _confirmed_generation(user)])



class MFAStartSerializer(serializers.Serializer):
    challenge = serializers.CharField(min_length=32, max_length=128)


class MFACompleteSerializer(MFAStartSerializer):
    code = serializers.CharField(min_length=6, max_length=32)


def _cache_key(challenge):
    if challenge.startswith(SETTINGS_CHALLENGE_PREFIX):
        prefix = SETTINGS_CACHE_PREFIX
    elif challenge.startswith(GOOGLE_CHALLENGE_PREFIX):
        prefix = GOOGLE_CACHE_PREFIX
    elif challenge.startswith(PRIMARY_CHALLENGE_PREFIX):
        prefix = PRIMARY_CACHE_PREFIX
    else:
        # Legacy cache records cannot carry the new proof generation.
        prefix = "control:mfa-api:"
    return prefix + digest("control-mfa:" + challenge)


def issue_api_challenge(user, *, login_method=None, settings_session=None, google_identity=None):
    """Return bearer proof usable only for the MFA endpoints, never as an API token."""
    challenge = secrets.token_urlsafe(32)
    principal = str(user.pk)
    if settings_session is not None:
        # A separate cache namespace means older images cannot mistake a
        # settings challenge for a primary email/Google sign-in proof. Actor
        # and session are stored together so partial cache eviction cannot
        # silently drop the original-session restriction.
        challenge = SETTINGS_CHALLENGE_PREFIX + challenge
        principal = {"user": str(user.pk), "session": str(settings_session.pk)}
    elif login_method == ControlToken.LoginMethod.GOOGLE:
        if (google_identity is None or google_identity.user_id != user.pk
                or google_identity.provider != "google"):
            raise ValidationError("Google account authorization changed. Sign in again.")
        challenge = GOOGLE_CHALLENGE_PREFIX + challenge
        principal = {"user": str(user.pk), "identity": str(google_identity.pk),
                     "subject": google_identity.subject}
    else:
        # Older rolling images only read control:mfa-api; never permit them
        # to consume a challenge issued with the new generation contract.
        challenge = PRIMARY_CHALLENGE_PREFIX + challenge
    key = _cache_key(challenge)
    cache.set(key, principal, timeout=CHALLENGE_SECONDS)
    bind_api_challenge(key, user, timeout=CHALLENGE_SECONDS)
    _bind_mfa_generation(key, user)
    # Preserve old challenge records during rolling deploys. Metadata cannot
    # grant admission and is only read after the existing challenge checks.
    if login_method in REGULAR_LOGIN_METHODS:
        cache.set(key + ":login_method", login_method, timeout=CHALLENGE_SECONDS)
    return challenge


def challenge_payload(user, *, login_method=None, settings_session=None, google_identity=None):
    enrolling = not has_mfa(user)
    return {
        "requires_mfa": True,
        "enrollment_required": enrolling,
        "can_skip_enrollment": (
            settings_session is None and enrolling and authenticator_optional(user)
        ),
        "challenge": issue_api_challenge(
            user, login_method=login_method, settings_session=settings_session,
            google_identity=google_identity,
        ),
        "expires_in": CHALLENGE_SECONDS,
    }


def _issue_deferred_session(user, *, request=None, login_method=None):
    token, raw = _issue_control_token(
        user, dashboard_without_mfa=True, request=request, login_method=login_method,
    )
    return _auth_payload(user, token, raw)


def _store_preference(user):
    UserMFA.objects.update_or_create(user=user, defaults={
        "encrypted_secret": "",
        "confirmed_at": None,
        "last_counter": -1,
        "recovery_digests": [],
        "enrollment_deferred": True,
    })


def _challenge_principal(key):
    record = cache.get(key)
    if key.startswith(SETTINGS_CACHE_PREFIX):
        if (not isinstance(record, dict) or set(record) != {"user", "session"}
                or not isinstance(record["user"], str) or not isinstance(record["session"], str)):
            return None, None
        return record["user"], record["session"]
    if key.startswith(GOOGLE_CACHE_PREFIX):
        if (not isinstance(record, dict) or set(record) != {"user", "identity", "subject"}
                or not all(isinstance(value, str) and value for value in record.values())):
            return None, None
        return record["user"], None
    return (record, None) if isinstance(record, str) else (None, None)


def _challenge_current(key, user, *, lock=False):
    user_id, session_id = _challenge_principal(key)
    if (not user.is_active or user_id != str(user.pk) or not api_challenge_current(key, user)
            or not _mfa_generation_current(key, user)):
        return False
    if key.startswith(GOOGLE_CACHE_PREFIX):
        record = cache.get(key)
        if not isinstance(record, dict):
            return False
        try:
            identity_id = UUID(record["identity"])
        except (KeyError, TypeError, ValueError):
            return False
        identity = OAuthIdentity.objects.filter(
            pk=identity_id, user=user, provider="google", subject=record.get("subject"),
        )
        if lock:
            identity = identity.select_for_update()
        # Materialize the exact row rather than an unlocked existence probe.
        return identity.first() is not None
    if not key.startswith(SETTINGS_CACHE_PREFIX):
        return True
    if session_id is None:
        return False
    try:
        session_id = UUID(session_id)
    except ValueError:
        return False
    sessions = ControlToken.objects.filter(
        pk=session_id, user=user, name="Dashboard session", is_active=True,
        revoked_at__isnull=True, expires_at__gt=timezone.now(),
    )
    if lock:
        sessions = sessions.select_for_update()
    session = sessions.first()
    return bool(
        session is not None and not getattr(session, "purpose", "")
        and (session.login_method is None or session.login_method in REGULAR_LOGIN_METHODS)
    )


def _challenge_user(challenge):
    key = _cache_key(challenge)
    user_id, _ = _challenge_principal(key)
    if not user_id:
        raise ValidationError("MFA challenge is invalid or expired.")
    attempts_key = key + ":attempts"
    if cache.get(attempts_key, 0) >= MAX_MFA_ATTEMPTS:
        cache.delete(key)
        raise ValidationError("Too many attempts. Sign in again.")
    user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if user is None or not _challenge_current(key, user):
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
        if not _challenge_current(key, user, lock=True):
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
        if not _challenge_current(key, user, lock=True):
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
        token, raw = _issue_control_token(
            user, mfa_verified=True, request=request, login_method=cache.get(key + ":login_method"),
        )
        cache.delete_many([
            key, attempts_key, key + ":enrollments", key + ":login_method",
            key + ":recovery_epoch", key + ":identity_stamp", key + ":mfa_generation",
        ])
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
            key.startswith(SETTINGS_CACHE_PREFIX)
            or not _challenge_current(key, user, lock=True)
            or not authenticator_optional(user) or has_mfa(user)
        ):
            raise ValidationError("Authenticator setup cannot be skipped for this account.")
        _store_preference(user)
        response = _issue_deferred_session(
            user, request=request, login_method=cache.get(key + ":login_method"),
        )
        cache.delete_many([
            key, attempts_key, key + ":enrollments", key + ":login_method",
            key + ":recovery_epoch", key + ":identity_stamp", key + ":mfa_generation",
        ])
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
        if (session is None or getattr(session, "purpose", "") or has_mfa(user)
                or (session.login_method is not None
                    and session.login_method not in REGULAR_LOGIN_METHODS)):
            raise ValidationError("Sign into the dashboard to start authenticator enrollment.")
        return Response(challenge_payload(
            user, login_method=session.login_method, settings_session=session,
        ))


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
        session = ControlToken.objects.select_for_update().filter(
            pk=request.auth.pk, user=user, name="Dashboard session", is_active=True,
            revoked_at__isnull=True, expires_at__gt=timezone.now(),
            mfa_verified_at__isnull=False,
        ).first()
        if (not user.is_active or not authenticator_removable(user) or session is None
                or getattr(session, "purpose", "")
                or (session.login_method is not None
                    and session.login_method not in REGULAR_LOGIN_METHODS)):
            raise ValidationError("Sign in with your authenticator before turning it off.")
        check_code(user, data.validated_data["code"])
        _store_preference(user)
        # Rotate the cache generation while the same exact user is locked;
        # any pre-disable proof (including an earlier unenrolled generation)
        # is invalid and a missing global cache value always fails closed.
        next_generation = secrets.token_urlsafe(32)
        generation_key = _mfa_generation_key(user)
        cache.set(generation_key, next_generation, timeout=CHALLENGE_SECONDS * 2)
        if cache.get(generation_key) != next_generation:
            raise ValidationError("Could not update authenticator security. Try again.")
        now = timezone.now()
        # Deliberate MFA disable also revokes backup factors and pending proofs.
        RecoveryPasskey.objects.filter(identity__user=user, revoked_at__isnull=True).update(
            revoked_at=now,
        )
        RecoveryPasskeyChallenge.objects.filter(identity__user=user).update(
            consumed_at=now, pending_encrypted_secret="",
        )
        ControlToken.objects.filter(user=user, is_active=True).update(
            is_active=False, revoked_at=now,
        )
        return Response(_issue_deferred_session(
            user, request=request, login_method=session.login_method,
        ))
