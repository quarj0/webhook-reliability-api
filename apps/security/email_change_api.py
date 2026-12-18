"""Start and confirm an account email change from a fresh dashboard session."""

import logging
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.controlplane.account_erasure import digest
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountEmailChange, ControlToken
from apps.controlplane.serializers import USERNAME_MAX_LENGTH
from apps.security.login_sessions_api import _active_sessions
from apps.security.mfa import has_mfa
from apps.security.passwordless import _mail

User = get_user_model()
logger = logging.getLogger(__name__)
CODE_LIFETIME = timedelta(minutes=15)
SESSION_FRESHNESS = timedelta(minutes=20)
MAX_ATTEMPTS = 5


class StartEmailChangeSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=USERNAME_MAX_LENGTH)


class ConfirmEmailChangeSerializer(serializers.Serializer):
    code = serializers.RegexField(r"^[0-9]{6}$")


def _require_fresh_dashboard_session(request):
    session = request.auth
    now = timezone.now()
    if (
        session.name != "Dashboard session"
        or session.created_at < now - SESSION_FRESHNESS
        or (
            has_mfa(request.user)
            and (
                not session.mfa_verified_at
                or session.mfa_verified_at < now - SESSION_FRESHNESS
            )
        )
    ):
        raise PermissionDenied(
            "Sign in again in this browser before changing your email."
        )
    if not request.user.email:
        raise ValidationError(
            {"email": "No current email address is set on this account."}
        )
    return session


def _normalize_email(value):
    return value.strip().lower()


def _send_email_change_code(new_email, code):
    _mail(
        new_email,
        "Confirm your Hookstride email change",
        (
            f"Your verification code is: {code}\n\n"
            "This code expires in 15 minutes. If you did not request an email change, "
            "you can safely ignore this message."
        ),
    )


def _notify_previous_email(old_email, new_email):
    _mail(
        old_email,
        "Your Hookstride account email was changed",
        (
            f"Your Hookstride sign-in email was changed to {new_email}.\n\n"
            "All other dashboard sessions have been signed out. "
            "If you did not make this change, contact support immediately."
        ),
    )


class AccountEmailChangeStartView(ControlPlaneAuthenticatedView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account_email_change"

    @extend_schema(
        request=StartEmailChangeSerializer, responses={202: OpenApiTypes.OBJECT}
    )
    @transaction.atomic
    def post(self, request):
        session = _require_fresh_dashboard_session(request)
        form = StartEmailChangeSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        new_email = _normalize_email(form.validated_data["email"])

        user = User.objects.select_for_update().get(pk=request.user.pk)
        now = timezone.now()
        if (
            not user.is_active
            or not ControlToken.objects.filter(
                pk=session.pk,
                user=user,
                is_active=True,
                revoked_at__isnull=True,
                expires_at__gt=now,
            ).exists()
        ):
            raise PermissionDenied("Sign in again before changing your email.")

        if new_email == _normalize_email(user.email):
            raise ValidationError({"email": "Enter a different email address."})

        if User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
            raise ValidationError({"email": "That email address is already in use."})

        code = f"{secrets.randbelow(1_000_000):06d}"
        expires_at = now + CODE_LIFETIME
        AccountEmailChange.objects.update_or_create(
            user=user,
            defaults={
                "session": session,
                "new_email": new_email,
                "code_digest": digest(code),
                "attempts": 0,
                "expires_at": expires_at,
            },
        )
        transaction.on_commit(lambda: _send_email_change_code(new_email, code))
        return Response(
            {"pending_email": new_email, "expires_at": expires_at.isoformat()},
            status=status.HTTP_202_ACCEPTED,
        )


class AccountEmailChangeConfirmView(ControlPlaneAuthenticatedView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account_email_change"

    @extend_schema(
        request=ConfirmEmailChangeSerializer, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request):
        session = _require_fresh_dashboard_session(request)
        form = ConfirmEmailChangeSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        code = form.validated_data["code"]

        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            now = timezone.now()
            if not user.is_active:
                raise PermissionDenied("This account is no longer active.")
            if request.auth is None or request.auth.name != "Dashboard session":
                raise PermissionDenied("A signed-in dashboard session is required.")
            if not (
                _active_sessions(user, now)
                .select_for_update()
                .filter(pk=request.auth.pk)
                .exists()
            ):
                raise PermissionDenied("This session is no longer active.")
            pending = (
                AccountEmailChange.objects.select_for_update()
                .filter(user=user, session=session)
                .first()
            )
            if not pending:
                return Response(
                    {"code": ["No pending email change found for this session."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if pending.expires_at <= now or pending.attempts >= MAX_ATTEMPTS:
                pending.delete()
                return Response(
                    {"code": ["Verification code expired. Request a new code."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if not secrets.compare_digest(pending.code_digest, digest(code)):
                pending.attempts += 1
                if pending.attempts >= MAX_ATTEMPTS:
                    pending.delete()
                    return Response(
                        {"code": ["Too many attempts. Request a new code."]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                pending.save(update_fields=["attempts"])
                return Response(
                    {"code": ["Invalid verification code."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            old_email = user.email
            new_email = pending.new_email
            if (
                User.objects.filter(email__iexact=new_email)
                .exclude(pk=user.pk)
                .exists()
            ):
                pending.delete()
                return Response(
                    {"email": ["That email address is already in use."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            update_fields = ["email"]
            user.email = new_email
            if _normalize_email(user.username) == _normalize_email(old_email):
                user.username = new_email
                update_fields.append("username")
            # Rotate the passwordless user's session hash so existing /app/
            # sessions fail validation on their next request without a table scan.
            if not user.has_usable_password():
                user.set_unusable_password()
                update_fields.append("password")

            try:
                user.save(update_fields=update_fields)
            except IntegrityError:
                return Response(
                    {"email": ["That email address is already in use."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            pending.delete()
            _active_sessions(user, now).exclude(pk=request.auth.pk).update(
                is_active=False, revoked_at=now
            )

            def _notify_old_email():
                try:
                    _mail(
                        old_email,
                        "Your Hookstride email address was changed",
                        (
                            f"Your account email was updated to {new_email}. "
                            "All other dashboard sessions have been signed out."
                        ),
                    )
                except Exception:
                    logger.exception(
                        "Failed to send post-commit email-change notice for user=%s",
                        user.pk,
                    )

            transaction.on_commit(_notify_old_email)
            return Response({"email": new_email}, status=status.HTTP_200_OK)
