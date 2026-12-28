"""Start and confirm an account email change from a fresh dashboard session."""

import logging
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import APIException, PermissionDenied, Throttled, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountEmailChange, ControlToken, EmailChallenge, OAuthIdentity
from apps.controlplane.serializers import USERNAME_MAX_LENGTH
from apps.security.login_sessions_api import _active_sessions
from apps.security.mfa import has_mfa
from apps.security.models import RecoveryPasskeyChallenge, WorkspaceSAMLBinding
from apps.security.passwordless import (
    _mail,
    digest,
    email_address,
    require_secure_transport,
    throttle,
)

User = get_user_model()
logger = logging.getLogger(__name__)
CODE_LIFETIME = timedelta(minutes=15)
SESSION_FRESHNESS = timedelta(minutes=20)
MAX_ATTEMPTS = 5
DIGEST_VERSION = "g:"


class EmailDeliveryUnavailable(APIException):
    status_code = 503
    default_detail = "Email verification is temporarily unavailable."


class StartEmailChangeSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=USERNAME_MAX_LENGTH)


class CancelEmailChangeSerializer(serializers.Serializer):
    challenge = serializers.RegexField(r"\A[a-f0-9]{64}\Z")


class ConfirmEmailChangeSerializer(CancelEmailChangeSerializer):
    code = serializers.RegexField(r"\A[0-9]{6}\Z")


def _response(data=None, *, code=status.HTTP_200_OK):
    response = Response(data, status=code)
    response["Cache-Control"] = "private, no-store"
    return response


def _locked_identity(request, *, fresh):
    require_secure_transport(request._request)
    user = User.objects.select_for_update().filter(pk=request.user.pk, is_active=True).first()
    now = timezone.now()
    if user is None:
        raise PermissionDenied("This account is no longer active.")
    session = _active_sessions(user, now).select_for_update().filter(pk=request.auth.pk).first()
    if session is None:
        raise PermissionDenied("A signed-in dashboard session is required.")
    if fresh and (
        session.created_at < now - SESSION_FRESHNESS
        or (has_mfa(user) and (
            not session.mfa_verified_at or session.mfa_verified_at < now - SESSION_FRESHNESS
        ))
    ):
        raise PermissionDenied("Sign in again in this browser before changing your email.")
    return user, session, now


def _require_changeable_identity(user):
    # Linked Google accounts must keep their provider identity coherent.
    if (
        user.is_staff or user.is_superuser
        or not user.email or email_address(user.username) != email_address(user.email)
        or user.has_usable_password() or OAuthIdentity.objects.filter(user=user).exists()
        or WorkspaceSAMLBinding.objects.filter(membership__user=user).exists()
    ):
        raise PermissionDenied("This sign-in identity requires a linked-account email change.")


def _target_taken(user, target):
    return User.objects.exclude(pk=user.pk).filter(
        Q(email__iexact=target) | Q(username__iexact=target)
    ).exists()


def _code_digest(user, pending, code):
    # Bind the proof to its exact generation, session, identity and destination.
    return DIGEST_VERSION + digest(
        f"email-change:v1:{pending.pk}:{user.pk}:{pending.session_id}:"
        f"{email_address(user.email)}:{user.get_session_auth_hash()}:{pending.new_email}:{code}"
    )[:62]


def _generation(pending):
    return digest(
        f"email-change-generation:v1:{pending.pk}:{pending.user_id}:{pending.session_id}"
    )


def _summary(pending):
    return {
        "challenge": _generation(pending),
        "pending_email": pending.new_email,
        "expires_at": pending.expires_at.isoformat(),
    }


def _notify_previous_email(old_email):
    try:
        _mail(
            old_email,
            "Your Hookstride account email was changed",
            "Your account email was updated. All other dashboard sessions have been "
            "signed out. If you did not make this change, contact support immediately.",
        )
    except Exception as exc:
        logger.warning("Email change security notification failed (%s)", type(exc).__name__)


class AccountEmailChangeView(ControlPlaneAuthenticatedView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account_email_change"

    def get_throttles(self):
        # Read/cancel/capability discovery must not exhaust the code-attempt budget.
        if self.request.method in ("GET", "HEAD", "OPTIONS", "DELETE"):
            self.throttle_scope = "account_email_change_read"
        return super().get_throttles()


class AccountEmailChangeStartView(AccountEmailChangeView):

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def get(self, request):
        user, session, now = _locked_identity(request, fresh=False)
        pending = AccountEmailChange.objects.filter(
            user=user, session=session, expires_at__gt=now, attempts__lt=MAX_ATTEMPTS,
            code_digest__startswith=DIGEST_VERSION,
        ).first()
        return _response({"pending": _summary(pending) if pending else None})

    @extend_schema(request=CancelEmailChangeSerializer, responses={204: None})
    @transaction.atomic
    def delete(self, request):
        user, session, _ = _locked_identity(request, fresh=False)
        form = CancelEmailChangeSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        generation = form.validated_data["challenge"]
        pending = AccountEmailChange.objects.filter(user=user, session=session).first()
        if pending and secrets.compare_digest(generation, _generation(pending)):
            pending.delete()
        return _response(code=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=StartEmailChangeSerializer, responses={202: OpenApiTypes.OBJECT}
    )
    @transaction.atomic
    def post(self, request):
        form = StartEmailChangeSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        new_email = email_address(form.validated_data["email"])
        user, session, now = _locked_identity(request, fresh=True)
        _require_changeable_identity(user)
        if new_email == email_address(user.email):
            raise ValidationError({"email": "Enter a different email address."})

        # Preserve the existing explicit duplicate-address response, while
        # bounding attempts against a target across all authenticated accounts.
        if not throttle(f"email-change:target:{digest(new_email)}", seconds=60):
            raise Throttled(wait=60)
        if _target_taken(user, new_email):
            raise ValidationError({"email": "That email address is already in use."})

        code = f"{secrets.randbelow(1_000_000):06d}"
        AccountEmailChange.objects.filter(user=user).delete()
        pending = AccountEmailChange.objects.create(
            user=user, session=session, new_email=new_email, code_digest="",
            expires_at=now + CODE_LIFETIME,
        )
        pending.code_digest = _code_digest(user, pending, code)
        pending.save(update_fields=["code_digest"])

        def send():
            try:
                _mail(
                    new_email,
                    "Confirm your Hookstride email change",
                    f"Your verification code is: {code}\n\n"
                    "This code expires in 15 minutes. If you did not request an email "
                    "change, you can safely ignore this message.",
                )
            except Exception:
                # A failed send must not remove a replacement generation.
                AccountEmailChange.objects.filter(
                    pk=pending.pk, user=user, session=session,
                ).delete()
                raise EmailDeliveryUnavailable() from None

        transaction.on_commit(send)
        return _response(_summary(pending), code=status.HTTP_202_ACCEPTED)


class AccountEmailChangeConfirmView(AccountEmailChangeView):

    @extend_schema(
        request=ConfirmEmailChangeSerializer, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request):
        form = ConfirmEmailChangeSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        code = form.validated_data["code"]
        generation = form.validated_data["challenge"]
        with transaction.atomic():
            user, session, now = _locked_identity(request, fresh=True)
            _require_changeable_identity(user)
            pending = AccountEmailChange.objects.select_for_update().filter(
                user=user, session=session,
            ).first()
            if pending is None or not secrets.compare_digest(generation, _generation(pending)):
                return _response(
                    {"code": ["No pending email change found for this session."]},
                    code=status.HTTP_400_BAD_REQUEST,
                )
            if (pending.expires_at <= now or pending.attempts >= MAX_ATTEMPTS
                    or not pending.code_digest.startswith(DIGEST_VERSION)):
                pending.delete()
                return _response(
                    {"code": ["Verification code expired. Request a new code."]},
                    code=status.HTTP_400_BAD_REQUEST,
                )

            if not secrets.compare_digest(pending.code_digest, _code_digest(user, pending, code)):
                pending.attempts += 1
                if pending.attempts >= MAX_ATTEMPTS:
                    pending.delete()
                    return _response(
                        {"code": ["Too many attempts. Request a new code."]},
                        code=status.HTTP_400_BAD_REQUEST,
                    )
                pending.save(update_fields=["attempts"])
                return _response(
                    {"code": ["Invalid verification code."]},
                    code=status.HTTP_400_BAD_REQUEST,
                )

            old_email, new_email = email_address(user.email), pending.new_email
            if new_email == old_email or _target_taken(user, new_email):
                pending.delete()
                return _response(
                    {"email": ["That email address is already in use."]},
                    code=status.HTTP_400_BAD_REQUEST,
                )
            try:
                # The inner savepoint keeps the outer transaction usable
                # if a concurrent signup claims the unique username.
                with transaction.atomic():
                    user.email = new_email
                    user.username = new_email
                    user.set_unusable_password()
                    user.save(update_fields=["email", "username", "password"])
            except IntegrityError:
                pending.delete()
                return _response(
                    {"email": ["That email address is already in use."]},
                    code=status.HTTP_400_BAD_REQUEST,
                )

            pending.delete()
            EmailChallenge.objects.filter(
                Q(email__iexact=old_email) | Q(email__iexact=new_email), expires_at__gt=now,
            ).update(expires_at=now)
            RecoveryPasskeyChallenge.objects.filter(
                identity__user=user, consumed_at__isnull=True,
            ).update(consumed_at=now, pending_encrypted_secret="")
            ControlToken.objects.filter(
                user=user, name="Dashboard session", is_active=True,
            ).exclude(pk=session.pk).update(
                is_active=False, revoked_at=now, login_ip=None,
                login_device=None, login_metadata_source=None,
            )
            transaction.on_commit(lambda: _notify_previous_email(old_email))
            return _response({"email": new_email})
