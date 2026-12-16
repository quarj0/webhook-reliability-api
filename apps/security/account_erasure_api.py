"""Start and confirm account deletion from the initiating dashboard browser."""

from datetime import timedelta
from secrets import compare_digest, token_urlsafe

import psycopg
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import Http404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied, Throttled, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.controlplane.account_erasure import (
    digest,
    freeze_account,
    unsettled_billing,
    workspace_scope,
)
from apps.controlplane.account_erasure_stores import journal_scope
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountErasure, AccountMembership, ControlToken
from apps.security.mfa import has_mfa
from apps.security.passwordless import _mail

User = get_user_model()
TOKEN_LIFETIME = timedelta(minutes=15)
SESSION_FRESHNESS = timedelta(minutes=20)


class StartErasureSerializer(serializers.Serializer):
    browser = serializers.RegexField(r"^[0-9a-f]{64}$")


class TypedErasureSerializer(serializers.Serializer):
    confirmation_email = serializers.CharField(max_length=254, trim_whitespace=False)


class ConfirmErasureSerializer(StartErasureSerializer):
    token = serializers.RegexField(r"^[a-zA-Z0-9_-]{43}$")


def require_browser_session(request, *, fresh):
    if not settings.ACCOUNT_ERASURE_ENABLED:
        raise Http404
    session = request.auth
    if session.name != "Dashboard session" or (
        fresh
        and (
            session.created_at < timezone.now() - SESSION_FRESHNESS
            or (
                has_mfa(request.user)
                and (
                    not session.mfa_verified_at
                    or session.mfa_verified_at < timezone.now() - SESSION_FRESHNESS
                )
            )
        )
    ):
        raise PermissionDenied("Sign in again in this browser before requesting account deletion.")
    if request.user.is_staff or request.user.is_superuser or not request.user.email:
        raise PermissionDenied("This account requires operator-assisted deletion.")
    return session


def current_scope(user):
    accounts = workspace_scope(user)
    if unsettled_billing(accounts, allow_bound_go=True):
        raise ValidationError(
            "Resolve pending payments, refunds, or Go allocations before deleting your account."
        )
    return accounts


class ErasureUnavailable(APIException):
    status_code = 503
    default_detail = "Account deletion is temporarily unavailable. Try again later."


class AccountErasureStartView(ControlPlaneAuthenticatedView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account_erasure"

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def get(self, request):
        require_browser_session(request, fresh=False)
        accounts = current_scope(request.user)
        workspaces = (
            AccountMembership.objects.filter(
                user=request.user,
                account_id__in=accounts,
            )
            .order_by("account__name")
            .values_list("account__name", flat=True)
        )
        return Response({"email": request.user.email, "workspaces": list(workspaces)})

    @extend_schema(request=TypedErasureSerializer, responses={202: None})
    @transaction.atomic
    def delete(self, request):
        session = require_browser_session(request, fresh=True)
        form = TypedErasureSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = User.objects.select_for_update().get(pk=request.user.pk)
        now = timezone.now()
        if (
            not user.is_active
            or not ControlToken.objects.filter(
                pk=session.pk, user=user, is_active=True,
                revoked_at__isnull=True, expires_at__gt=now,
            ).exists()
        ):
            raise PermissionDenied("Sign in again before deleting your account.")
        if form.validated_data["confirmation_email"] != user.email:
            raise ValidationError({"confirmation_email": "Enter the exact account email."})
        accounts = current_scope(user)
        approval, _ = AccountErasure.objects.update_or_create(
            user=user,
            defaults={
                "session": session,
                "token_digest": "",
                "browser_digest": "",
                "expires_at": now,
                "workspace_ids": [str(value) for value in accounts],
            },
        )
        freeze_account(approval)
        try:
            journal_scope(approval)
        except psycopg.Error:
            raise ErasureUnavailable() from None
        return Response(status=202)

    @extend_schema(request=StartErasureSerializer, responses={202: None})
    def post(self, request):
        session = require_browser_session(request, fresh=True)
        form = StartErasureSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        token = token_urlsafe(32)
        now = timezone.now()
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            if (
                not user.is_active
                or not ControlToken.objects.filter(pk=session.pk, is_active=True).exists()
            ):
                raise PermissionDenied("Sign in again before requesting account deletion.")
            accounts = current_scope(user)
            latest = AccountErasure.objects.filter(user=user).first()
            if latest and latest.expires_at > now + TOKEN_LIFETIME - timedelta(seconds=60):
                raise Throttled(wait=60)
            approval, _ = AccountErasure.objects.update_or_create(
                user=user,
                defaults={
                    "session": session,
                    "token_digest": digest(token),
                    "browser_digest": digest(form.validated_data["browser"]),
                    "expires_at": now + TOKEN_LIFETIME,
                    "workspace_ids": [str(value) for value in accounts],
                },
            )
        link = settings.HOOKSTRIDE_FRONTEND_ORIGIN + "/dashboard/account/confirm#token=" + token
        try:
            _mail(
                user.email,
                "Confirm your Hookstride account deletion",
                "Open this link in the same signed-in browser to confirm account deletion. "
                "The link expires in 15 minutes. Ignore it if you did not request deletion.\n\n"
                + link,
            )
        except Exception:
            AccountErasure.objects.filter(pk=approval.pk, token_digest=digest(token)).delete()
            raise
        return Response(status=202)


class AccountErasureConfirmView(ControlPlaneAuthenticatedView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account_erasure"

    @extend_schema(request=ConfirmErasureSerializer, responses={202: None})
    @transaction.atomic
    def post(self, request):
        session = require_browser_session(request, fresh=False)
        form = ConfirmErasureSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        # Keep lock ordering consistent with request issuance.
        user = User.objects.select_for_update().get(pk=request.user.pk)
        approval = AccountErasure.objects.select_for_update().filter(user=user).first()
        if (
            not user.is_active
            or not approval
            or approval.confirmed_at
            or approval.expires_at <= timezone.now()
            or approval.session_id != session.pk
            or not ControlToken.objects.filter(
                pk=session.pk,
                is_active=True,
                revoked_at__isnull=True,
                expires_at__gt=timezone.now(),
            ).exists()
            or not compare_digest(approval.browser_digest, digest(form.validated_data["browser"]))
            or not compare_digest(approval.token_digest, digest(form.validated_data["token"]))
        ):
            raise PermissionDenied(
                "Use the original signed-in browser and a current deletion link."
            )
        freeze_account(approval)
        # Record the authorized erasure outside the restored stores before acknowledging it.
        try:
            journal_scope(approval)
        except psycopg.Error:
            raise ErasureUnavailable() from None
        return Response(status=202)
