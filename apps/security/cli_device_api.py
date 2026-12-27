"""Browser-approved, short-lived, single-workspace CLI device authorization."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import (
    CLI_DEVICE_TOKEN_NAME,
    CLI_DEVICE_TOKEN_PURPOSE,
    AccountMembership,
    CLIDeviceGrant,
    ControlToken,
    UserMFA,
    UserPublicIdentity,
)

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
DEVICE_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z")
USER_RE = re.compile(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}\Z")
EXPIRY = 600
INTERVAL = 5
MAX_INTERVAL = 30
FRESH = timedelta(minutes=20)
TOKEN_LIFETIME = timedelta(hours=8)
VERIFICATION_ORIGINS = frozenset(
    {
        "https://hookstride.com",
        "https://hookstride-dev.quarjoba.workers.dev",
    }
)


class DeviceUnavailable(APIException):
    status_code = 503
    default_detail = "CLI authorization is temporarily unavailable."


class DeviceStartThrottle(AnonRateThrottle):
    scope = "cli_device_start"

    def get_rate(self):
        return "20/hour"


class DevicePollThrottle(AnonRateThrottle):
    scope = "cli_device_poll"

    def get_rate(self):
        return "120/min"


class DeviceApprovalThrottle(UserRateThrottle):
    scope = "cli_device_browser"

    def get_rate(self):
        return "30/hour"


class PrivateResponseMixin:
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


class StrictInput(serializers.Serializer):
    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields):
            raise serializers.ValidationError("Unexpected authorization fields.")
        return super().to_internal_value(data)


class DeviceStartInput(StrictInput):
    pass


class DevicePollInput(StrictInput):
    device_code = serializers.RegexField(DEVICE_RE, trim_whitespace=False, max_length=43)


class BrowserCodeInput(StrictInput):
    user_code = serializers.CharField(max_length=9)

    def validate_user_code(self, value):
        code = value.upper()
        if not value.isascii() or not USER_RE.fullmatch(code):
            raise serializers.ValidationError("Enter the displayed CLI code.")
        return code


class BrowserDecisionInput(BrowserCodeInput):
    decision = serializers.ChoiceField(choices=("approve", "deny"))
    workspace_id = serializers.UUIDField(required=False)

    def validate(self, data):
        if (data["decision"] == "approve") != ("workspace_id" in data):
            raise serializers.ValidationError("Select a workspace only when approving.")
        return data


def _digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _code_digest(value):
    # Human codes have less entropy; a DB reader must not be able to
    # enumerate them without the independent application secret.
    return hmac.new(
        settings.SECRET_KEY.encode(),
        ("cli-user-code:" + value).encode("ascii"),
        hashlib.sha256,
    ).hexdigest()


def _require_fresh_dashboard(request, *, lock=False):
    now = timezone.now()
    query = ControlToken.objects.select_related("user")
    if lock:
        query = query.select_for_update(nowait=True, of=("self", "user"))
    try:
        with transaction.atomic():
            token = query.filter(
                pk=request.auth.pk,
                user=request.user,
                user__is_active=True,
                purpose="",
                name="Dashboard session",
                login_method__in=(
                    ControlToken.LoginMethod.EMAIL_CODE,
                    ControlToken.LoginMethod.GOOGLE,
                    ControlToken.LoginMethod.PASSWORD,
                ),
                is_active=True,
                revoked_at__isnull=True,
                expires_at__gt=now,
                mfa_verified_at__gte=now - FRESH,
                created_at__gte=now - FRESH,
                dashboard_without_mfa=False,
            ).first()
            if (
                not token
                or not token.is_usable()
                or not _valid_mfa(token, lock=lock)
                or token.created_at < timezone.now() - FRESH
                or token.mfa_verified_at < timezone.now() - FRESH
            ):
                raise PermissionDenied(
                    "Sign in again in your browser and verify MFA before approving CLI access."
                )
            return token
    except DatabaseError:
        raise PermissionDenied("Browser authorization changed. Start a new sign-in.") from None


def _valid_mfa(token, *, lock=False):
    if token.mfa_verified_at is None:
        return False
    query = UserMFA.objects.filter(
        user_id=token.user_id,
        confirmed_at__isnull=False,
        confirmed_at__lte=token.mfa_verified_at,
    )
    if lock:
        query = query.select_for_update(nowait=True, of=("self",))
    return query.first() is not None


def _locked_membership(**filters):
    return (
        AccountMembership.objects.select_related("account")
        .select_for_update(
            nowait=True,
            of=("self", "account"),
        )
        .filter(**filters)
        .first()
    )


def _pending_lookup(code, now):
    grant = (
        CLIDeviceGrant.objects.select_for_update()
        .filter(
            user_code_digest=_code_digest(code),
            expires_at__gt=now,
            approved_at__isnull=True,
            denied_at__isnull=True,
            consumed_at__isnull=True,
        )
        .first()
    )
    if not grant or grant.expires_at <= timezone.now():
        raise PermissionDenied("The CLI code is unavailable. Start a new sign-in.")
    return grant


def _remove_old_grants(now):
    # Opportunistic bounded cleanup. Never delete an active issued grant.
    stale = list(
        CLIDeviceGrant.objects.filter(
            Q(token__isnull=True, expires_at__lt=now - timedelta(hours=1))
            | Q(token__expires_at__lt=now - timedelta(days=7))
        )
        .order_by("expires_at")
        .values_list("pk", flat=True)[:100]
    )
    if stale:
        CLIDeviceGrant.objects.filter(pk__in=stale).filter(
            Q(token__isnull=True, expires_at__lt=now - timedelta(hours=1))
            | Q(token__expires_at__lt=now - timedelta(days=7))
        ).delete()


class CLIDeviceStartView(PrivateResponseMixin, APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [DeviceStartThrottle]

    @extend_schema(request=DeviceStartInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        DeviceStartInput(data=request.data).is_valid(raise_exception=True)
        origin = settings.HOOKSTRIDE_FRONTEND_ORIGIN
        if origin not in VERIFICATION_ORIGINS:
            raise DeviceUnavailable()
        now = timezone.now()
        _remove_old_grants(now)
        for _ in range(3):
            device = secrets.token_urlsafe(32)
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
            code = code[:4] + "-" + code[4:]
            try:
                with transaction.atomic():
                    CLIDeviceGrant.objects.create(
                        device_digest=_digest(device),
                        user_code_digest=_code_digest(code),
                        expires_at=now + timedelta(seconds=EXPIRY),
                        next_poll_at=now + timedelta(seconds=INTERVAL),
                    )
                break
            except IntegrityError:
                continue
        else:
            raise DeviceUnavailable()
        return Response(
            {
                "device_code": device,
                "user_code": code,
                "verification_uri": origin + "/cli/authorize",
                "expires_in": EXPIRY,
                "interval": INTERVAL,
            },
            status=status.HTTP_201_CREATED,
        )


class CLIDeviceInspectView(PrivateResponseMixin, ControlPlaneAuthenticatedView):
    throttle_classes = [DeviceApprovalThrottle]

    @extend_schema(request=BrowserCodeInput, responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        session = _require_fresh_dashboard(request)
        form = BrowserCodeInput(data=request.data)
        form.is_valid(raise_exception=True)
        code = form.validated_data["user_code"]
        grant = _pending_lookup(code, timezone.now())
        session = _require_fresh_dashboard(request, lock=True)
        if grant.inspected_session_id not in (None, session.pk):
            raise PermissionDenied("The CLI code is unavailable. Start a new sign-in.")
        members = list(
            AccountMembership.objects.filter(
                user=request.user,
                is_active=True,
                account__is_active=True,
            )
            .select_related("account")
            .order_by("account__name", "account_id")[:101]
        )
        if not members or len(members) > 100:
            raise PermissionDenied("No eligible workspace for this authorization.")
        roster = {
            str(member.account_id): {"membership_id": str(member.pk), "role": member.role}
            for member in members
        }
        if grant.inspected_session_id is None:
            grant.inspected_session = session
            grant.inspected_memberships = roster
            grant.save(update_fields=["inspected_session", "inspected_memberships"])
        elif grant.inspected_memberships != roster:
            raise PermissionDenied("Workspace access changed. Start a new sign-in.")
        return Response(
            {
                "user_code": code,
                "expires_at": grant.expires_at,
                "actor": {
                    "id": str(UserPublicIdentity.for_user(request.user)),
                    "email": request.user.email,
                },
                "workspaces": [
                    {"id": str(member.account_id), "name": member.account.name, "role": member.role}
                    for member in members
                ],
                "permission": "workspace_project_management",
            }
        )


class CLIDeviceDecideView(PrivateResponseMixin, ControlPlaneAuthenticatedView):
    throttle_classes = [DeviceApprovalThrottle]

    @extend_schema(request=BrowserDecisionInput, responses={204: None})
    @transaction.atomic
    def post(self, request):
        session = _require_fresh_dashboard(request)
        form = BrowserDecisionInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        now = timezone.now()
        grant = _pending_lookup(data["user_code"], now)
        session = _require_fresh_dashboard(request, lock=True)
        now = timezone.now()
        if grant.expires_at <= now or grant.inspected_session_id != session.pk:
            raise PermissionDenied(
                "Inspect this code using the same signed-in browser before deciding."
            )
        if data["decision"] == "deny":
            grant.denied_at = now
            grant.save(update_fields=["denied_at"])
        else:
            try:
                with transaction.atomic():
                    membership = _locked_membership(
                        user=request.user,
                        account_id=data["workspace_id"],
                        is_active=True,
                        account__is_active=True,
                    )
            except DatabaseError:
                raise PermissionDenied(
                    "Workspace authorization changed. Start a new sign-in."
                ) from None
            expected = grant.inspected_memberships.get(str(data["workspace_id"]))
            if membership is None or expected != {
                "membership_id": str(membership.pk),
                "role": membership.role,
            }:
                raise PermissionDenied("Workspace access changed. Start a new sign-in.")
            grant.membership = membership
            grant.workspace_id = membership.account_id
            grant.approved_role = membership.role
            grant.approved_at = now
            grant.save(update_fields=["membership", "workspace_id", "approved_role", "approved_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class CLIDevicePollView(PrivateResponseMixin, APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [DevicePollThrottle]

    @extend_schema(
        request=DevicePollInput, responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT}
    )
    @transaction.atomic
    def post(self, request):
        form = DevicePollInput(data=request.data)
        form.is_valid(raise_exception=True)
        now = timezone.now()
        grant = (
            CLIDeviceGrant.objects.select_for_update()
            .filter(
                device_digest=_digest(form.validated_data["device_code"]),
            )
            .first()
        )
        now = timezone.now()
        if not grant or grant.consumed_at is not None:
            return Response({"error": "invalid_grant"}, status=400)
        if grant.expires_at <= now:
            return Response({"error": "expired_token"}, status=400)
        if grant.denied_at is not None:
            return Response({"error": "access_denied"}, status=400)
        if grant.next_poll_at > now:
            grant.interval_seconds = min(MAX_INTERVAL, grant.interval_seconds + INTERVAL)
            grant.next_poll_at = now + timedelta(seconds=grant.interval_seconds)
            grant.save(update_fields=["interval_seconds", "next_poll_at"])
            return Response({"error": "slow_down", "interval": grant.interval_seconds}, status=400)
        grant.next_poll_at = now + timedelta(seconds=grant.interval_seconds)
        grant.save(update_fields=["next_poll_at"])
        if grant.approved_at is None:
            return Response({"error": "authorization_pending"}, status=400)
        try:
            with transaction.atomic():
                session = (
                    ControlToken.objects.select_related("user")
                    .select_for_update(
                        nowait=True,
                        of=("self", "user"),
                    )
                    .filter(pk=grant.inspected_session_id)
                    .first()
                )
                membership = _locked_membership(
                    pk=grant.membership_id,
                    user_id=session.user_id if session else None,
                    account_id=grant.workspace_id,
                    role=grant.approved_role,
                    is_active=True,
                    account__is_active=True,
                )
                authorized = bool(
                    session
                    and session.is_usable()
                    and _valid_mfa(session, lock=True)
                    and membership is not None
                    and grant.expires_at > timezone.now()
                )
        except DatabaseError:
            # A concurrent revoke, membership update or MFA change must not
            # race a new independent CLI token. Roll back even the earlier
            # polling timestamp: deferred FK checks at commit could otherwise
            # wait for the contested session/membership lock.
            transaction.set_rollback(True)
            return Response({"error": "access_denied"}, status=400)
        if not authorized:
            grant.denied_at = timezone.now()
            grant.save(update_fields=["denied_at"])
            return Response({"error": "access_denied"}, status=400)
        now = timezone.now()
        token, raw = ControlToken.issue(
            user=session.user,
            name=CLI_DEVICE_TOKEN_NAME,
            purpose=CLI_DEVICE_TOKEN_PURPOSE,
            expires_at=now + TOKEN_LIFETIME,
            mfa_verified=True,
        )
        # Preserve the MFA proof used for browser approval, not a newer
        # synthetic verification timestamp that could cross enrollment epochs.
        token.mfa_verified_at = session.mfa_verified_at
        token.save(update_fields=["mfa_verified_at"])
        grant.token = token
        grant.consumed_at = now
        grant.save(update_fields=["token", "consumed_at"])
        return Response(
            {"token": raw, "expires_at": token.expires_at, "workspace_id": str(grant.workspace_id)}
        )
