"""Typed, authenticated account erasure without email-link confirmation."""

from datetime import timedelta

import psycopg
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import Http404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.controlplane.account_erasure import (
    freeze_account,
    unsettled_billing,
    workspace_scope,
)
from apps.controlplane.account_erasure_stores import journal_scope
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountErasure, AccountMembership, ControlToken
from apps.security.mfa import has_mfa

User = get_user_model()
SESSION_FRESHNESS = timedelta(minutes=20)


class TypedErasureSerializer(serializers.Serializer):
    confirmation_email = serializers.CharField(max_length=254, trim_whitespace=False)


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
