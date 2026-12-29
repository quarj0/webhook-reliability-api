"""Attach frontend-observed sign-in metadata to one newly issued session."""

import hashlib
import hmac
import re
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView, User
from apps.controlplane.models import ControlToken
from apps.security.session_metadata import device_hint, normalized_ip, public_visitor_ip

MAX_BODY_BYTES = 2048
MAX_AGE_SECONDS = 120


def metadata_signature(secret, token_hash, body):
    # Bind the attestation to the exact issued bearer digest and payload, not to
    # a caller-selected account/session ID. The browser never knows the key.
    message = b"hookstride-login-metadata:v1\n" + token_hash.encode("ascii") + b"\n" + body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


class LoginMetadataInput(serializers.Serializer):
    timestamp = serializers.IntegerField()
    ip = serializers.CharField(allow_null=True, max_length=45)
    user_agent = serializers.CharField(allow_null=True, max_length=512, trim_whitespace=False)

    def to_internal_value(self, data):
        if (
            not isinstance(data, dict)
            or set(data) != {"timestamp", "ip", "user_agent"}
            or type(data["timestamp"]) is not int
            or any(data[key] is not None and not isinstance(data[key], str)
                   for key in ("ip", "user_agent"))
        ):
            raise serializers.ValidationError({"detail": "Invalid session metadata."})
        return super().to_internal_value(data)

    def validate_ip(self, value):
        if value is not None:
            value = normalized_ip(value)
            if value is None:
                raise serializers.ValidationError("Invalid IP address.")
        # The signed frontend may only know an intermediary (or no address).
        # Store a public visitor IP only; preserve device-only attestations.
        return public_visitor_ip(value)

    def validate_user_agent(self, value):
        if value is not None and any(not 32 <= ord(char) <= 126 for char in value):
            raise serializers.ValidationError("Invalid user agent.")
        return value


class LoginMetadataView(ControlPlaneAuthenticatedView):
    """Accept only a fresh, server-authenticated frontend attestation."""

    @extend_schema(request=LoginMetadataInput, responses={204: None, 403: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        if request.auth.name != "Dashboard session":
            raise PermissionDenied("A signed-in dashboard session is required.")
        secret = settings.HOOKSTRIDE_LOGIN_METADATA_SECRET
        provided = request.headers.get("X-Hookstride-Login-Metadata-Signature", "")
        if len(secret) < 32 or not re.fullmatch(r"[0-9a-f]{64}", provided):
            raise PermissionDenied("Invalid session metadata attestation.")
        # Read the exact bytes before DRF parses them. This also binds the
        # timestamp to the payload, preventing an attacker refreshing a replay.
        raw = request.body
        if len(raw) > MAX_BODY_BYTES:
            raise ValidationError({"detail": "Session metadata is too large."})
        expected = metadata_signature(secret, request.auth.token_hash, raw)
        if not hmac.compare_digest(provided, expected):
            raise PermissionDenied("Invalid session metadata attestation.")
        form = LoginMetadataInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        now = timezone.now()
        if not now.timestamp() - MAX_AGE_SECONDS <= data["timestamp"] <= now.timestamp() + 30:
            raise PermissionDenied("Session metadata attestation has expired.")
        user = User.objects.select_for_update().filter(pk=request.user.pk, is_active=True).first()
        if user is None:
            raise PermissionDenied("Sign in again to record session metadata.")
        session = ControlToken.objects.select_for_update().filter(
            pk=request.auth.pk, user=user, name="Dashboard session", purpose="", is_active=True,
            revoked_at__isnull=True, expires_at__gt=now,
            created_at__gte=now - timedelta(minutes=5),
        ).first()
        if session is None:
            raise PermissionDenied("Sign in again to record session metadata.")
        if session.login_metadata_source != "frontend_edge":
            session.login_ip = data["ip"]
            session.login_device = device_hint(data["user_agent"]) or session.login_device
            session.login_metadata_source = "frontend_edge"
            session.save(update_fields=["login_ip", "login_device", "login_metadata_source"])
        result = Response(status=status.HTTP_204_NO_CONTENT)
        result["Cache-Control"] = "private, no-store"
        return result
