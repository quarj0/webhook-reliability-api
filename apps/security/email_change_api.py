"""Change a primary email only through a distinct, session-bound proof."""

import hmac
import logging
import secrets
import uuid
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import APIException, PermissionDenied, Throttled, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.controlplane.base import ControlPlaneAuthenticatedView, User
from apps.controlplane.models import AccountEmailChange, ControlToken, EmailChallenge, OAuthIdentity
from apps.controlplane.serializers import UserSerializer
from apps.security.mfa import has_mfa
from apps.security.passwordless import (
    _mail,
    digest,
    email_address,
    require_secure_transport,
    throttle,
)

logger = logging.getLogger(__name__)
FRESHNESS = timedelta(minutes=20)
LIFETIME = timedelta(minutes=10)
MAX_ATTEMPTS = 5


class EmailDeliveryUnavailable(APIException):
    status_code = 503
    default_detail = "Email verification is temporarily unavailable."


class EmailChangeStartInput(serializers.Serializer):
    email = serializers.EmailField(max_length=150)

    def to_internal_value(self, data):
        if (
            not isinstance(data, dict) or set(data) != {"email"}
            or not isinstance(data["email"], str)
        ):
            raise ValidationError({"email": "Provide the new email only."})
        return super().to_internal_value(data)


class EmailChangeVerifyInput(serializers.Serializer):
    challenge = serializers.UUIDField()
    code = serializers.RegexField(r"\A[0-9]{6}\Z")

    def to_internal_value(self, data):
        if (
            not isinstance(data, dict) or set(data) != {"challenge", "code"}
            or any(not isinstance(data[key], str) for key in ("challenge", "code"))
        ):
            raise ValidationError({"detail": "Invalid verification request."})
        return super().to_internal_value(data)


def _response(data=None, *, code=status.HTTP_200_OK):
    response = Response(data, status=code)
    response["Cache-Control"] = "private, no-store"
    return response


def _locked_identity(request, *, fresh):
    """Authentication is not authority to change arbitrary credentials or targets."""
    require_secure_transport(request)
    if request.auth.name != "Dashboard session":
        raise PermissionDenied("A signed-in dashboard session is required.")
    user = User.objects.select_for_update().filter(pk=request.user.pk, is_active=True).first()
    now = timezone.now()
    if user is None or user.is_staff or user.is_superuser:
        raise PermissionDenied("This account requires operator-assisted email changes.")
    session = ControlToken.objects.select_for_update().filter(
        pk=request.auth.pk, user=user, name="Dashboard session", is_active=True,
        revoked_at__isnull=True, expires_at__gt=now,
    ).first()
    if session is None:
        raise PermissionDenied("Sign in again before changing your email.")
    if fresh and (
        session.created_at < now - FRESHNESS
        or (has_mfa(user) and (
            session.mfa_verified_at is None or session.mfa_verified_at < now - FRESHNESS
        ))
    ):
        raise PermissionDenied("Sign in again before changing your email.")
    return user, session, now


def _require_changeable_identity(user):
    # The existing Google sign-in contract rejects an address mismatch. Do not
    # silently disconnect or transfer an external identity or legacy username.
    if (
        not user.email or email_address(user.username) != email_address(user.email)
        or user.has_usable_password()
        or OAuthIdentity.objects.filter(user=user).exists()
    ):
        raise PermissionDenied("This sign-in identity requires a linked-account email change.")


def _target_taken(user, address):
    return User.objects.exclude(pk=user.pk).filter(
        Q(username__iexact=address) | Q(email__iexact=address)
    ).exists()


def _digest(challenge, session, previous, target, code):
    # No login/registration code can satisfy this separate purpose.
    return digest(f"email-change:v1:{challenge}:{session}:{previous}:{target}:{code}")


def _summary(challenge):
    return {
        "challenge": str(challenge.pk),
        "pending_email": challenge.target_email,
        "expires_at": challenge.expires_at,
    }


def _rate_limit(request, user, target):
    peer = request.META.get("REMOTE_ADDR", "")
    ip_key = f"email-change:ip:{digest(peer)}"
    if not cache.add(ip_key, 1, timeout=60) and cache.incr(ip_key) > 60:
        raise Throttled(wait=60)
    if not throttle(f"email-change:user:{digest(str(user.pk))}", seconds=60):
        raise Throttled(wait=60)
    if not throttle(f"email-change:target:{digest(target)}", seconds=60):
        raise Throttled(wait=60)


def _notify_previous(address):
    try:
        _mail(address, "Your Hookstride account email was changed",
              "Your primary account email was changed. If you did not make this change, "
              "contact Hookstride support immediately.")
    except Exception as exc:
        logger.warning("Email change security notification failed (%s)", type(exc).__name__)


class EmailChangeAuthenticatedView(ControlPlaneAuthenticatedView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account_email_change"


class AccountEmailChangeView(EmailChangeAuthenticatedView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def get(self, request):
        user, session, now = _locked_identity(request, fresh=False)
        challenge = AccountEmailChange.objects.filter(
            user=user, session=session, expires_at__gt=now, attempts__lt=MAX_ATTEMPTS,
        ).first()
        return _response({"pending": _summary(challenge) if challenge else None})

    @extend_schema(request=EmailChangeStartInput, responses={202: OpenApiTypes.OBJECT})
    def post(self, request):
        form = EmailChangeStartInput(data=request.data)
        form.is_valid(raise_exception=True)
        target = email_address(form.validated_data["email"])
        if len(target) > 150:
            raise ValidationError({"email": "Enter a shorter email address."})
        with transaction.atomic():
            user, session, now = _locked_identity(request, fresh=True)
            _require_changeable_identity(user)
            previous = email_address(user.email)
            if target == previous:
                raise ValidationError({"email": "Enter a different email address."})
            _rate_limit(request, user, target)
            # One current challenge per account, but only the issuing session
            # can inspect/verify/cancel it. A reserved address gets a decoy
            # challenge and no email, not an explicit account-existence signal.
            AccountEmailChange.objects.filter(user=user).delete()
            challenge_id = uuid.uuid4()
            code = f"{secrets.randbelow(1000000):06d}"
            deliverable = not _target_taken(user, target)
            challenge = AccountEmailChange.objects.create(
                id=challenge_id, user=user, session=session, previous_email=previous,
                target_email=target, deliverable=deliverable,
                code_digest=_digest(challenge_id, session.pk, previous, target, code),
                expires_at=now + LIFETIME,
            )
        if deliverable:
            try:
                _mail(target, "Verify your new Hookstride email",
                      f"Your email change verification code is {code}. It expires in 10 minutes. "
                      "If you did not request this change, ignore this email.")
            except Exception:
                # Never remove a replacement challenge from another request.
                AccountEmailChange.objects.filter(
                    pk=challenge_id, user=user, session=session,
                ).delete()
                raise EmailDeliveryUnavailable() from None
        return _response(_summary(challenge), code=status.HTTP_202_ACCEPTED)

    @extend_schema(request=None, responses={204: None})
    @transaction.atomic
    def delete(self, request):
        user, session, _ = _locked_identity(request, fresh=False)
        AccountEmailChange.objects.filter(user=user, session=session).delete()
        return _response(code=status.HTTP_204_NO_CONTENT)


class AccountEmailChangeVerifyView(EmailChangeAuthenticatedView):
    @extend_schema(request=EmailChangeVerifyInput, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        form = EmailChangeVerifyInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        changed = False
        with transaction.atomic():
            user, session, now = _locked_identity(request, fresh=True)
            _require_changeable_identity(user)
            challenge = AccountEmailChange.objects.select_for_update().filter(
                pk=data["challenge"], user=user, session=session,
                expires_at__gt=now, attempts__lt=MAX_ATTEMPTS,
            ).first()
            if challenge is not None:
                previous, target = challenge.previous_email, challenge.target_email
                correct = hmac.compare_digest(
                    challenge.code_digest,
                    _digest(challenge.pk, session.pk, previous, target, data["code"]),
                )
                challenge.attempts += 1
                challenge.save(update_fields=["attempts"])
                if (
                    correct and challenge.deliverable
                    and email_address(user.email) == previous
                    and target != previous and not _target_taken(user, target)
                ):
                    # The canonical normalized username is unique. Catch a
                    # concurrent registration/identity change in a savepoint.
                    try:
                        with transaction.atomic():
                            user.email = target
                            user.username = target
                            # Rotate the unusable marker, not a real password.
                            # This invalidates older Django sessions and MFA proofs,
                            # including if an address is later changed back.
                            user.set_unusable_password()
                            user.save(update_fields=["email", "username", "password"])
                    except IntegrityError:
                        challenge.delete()
                    else:
                        changed = True
                        challenge.delete()
                        EmailChallenge.objects.filter(
                            email__in=[previous, target], expires_at__gt=now,
                        ).update(expires_at=now)
                        # Keep the initiating dashboard session, revoke other
                        # interactive sessions; management credentials are
                        # account-bound and deliberately unchanged.
                        ControlToken.objects.filter(
                            user=user, name="Dashboard session", is_active=True,
                        ).exclude(pk=session.pk).update(
                            is_active=False, revoked_at=now, login_ip=None,
                            login_device=None, login_metadata_source=None,
                        )
                        transaction.on_commit(lambda: _notify_previous(previous))
        # Failed attempts commit; returning an exception inside the atomic
        # block would roll back the brute-force counter.
        if not changed:
            raise ValidationError({"code": "Invalid or expired verification code."})
        return _response(UserSerializer(user).data)
