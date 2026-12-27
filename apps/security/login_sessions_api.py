"""Account-wide interactive login-session inventory and revocation."""

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView, User
from apps.controlplane.models import CLI_DEVICE_TOKEN_PURPOSE, CLIDeviceGrant, ControlToken
from apps.security.session_metadata import public_visitor_ip


def _require_dashboard_session(request):
    if request.auth.name != "Dashboard session":
        raise PermissionDenied("A signed-in dashboard session is required.")


def _active_sessions(user, now):
    valid_device = CLIDeviceGrant.objects.filter(
        token_id=OuterRef("pk"),
        consumed_at__isnull=False,
        denied_at__isnull=True,
    )
    # This helper is also used by browser account-identity transactions.
    # EXISTS avoids a nullable outer join which PostgreSQL cannot row lock.
    return (
        ControlToken.objects.filter(
            user=user,
            is_active=True,
            revoked_at__isnull=True,
            expires_at__gt=now,
        )
        .alias(valid_cli_device=Exists(valid_device))
        .filter(
            Q(name="Dashboard session", purpose="")
            | Q(purpose=CLI_DEVICE_TOKEN_PURPOSE, valid_cli_device=True)
        )
    )


class SessionListQuery(serializers.Serializer):
    page = serializers.IntegerField(min_value=1, max_value=10000, default=1)
    page_size = serializers.IntegerField(min_value=1, max_value=100, default=50)


class LoginSessionListView(ControlPlaneAuthenticatedView):
    """Expose only active interactive credentials belonging to the caller."""

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        _require_dashboard_session(request)
        query = SessionListQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        page = query.validated_data["page"]
        size = query.validated_data["page_size"]
        offset = (page - 1) * size
        sessions = _active_sessions(request.user, timezone.now()).order_by("-created_at", "-pk")
        rows = list(sessions[offset : offset + size + 1])
        more = len(rows) > size
        response = Response(
            {
                "sessions": [
                    {
                        "id": str(token.pk),
                        "device": "Hookstride CLI"
                        if token.purpose == CLI_DEVICE_TOKEN_PURPOSE
                        else token.login_device,
                        # API peer addresses do not identify the visitor behind a BFF.
                        "ip": public_visitor_ip(token.login_ip)
                        if token.login_metadata_source == "frontend_edge"
                        else None,
                        "metadata_source": token.login_metadata_source,
                        "created_at": token.created_at,
                        "last_active": token.last_used_at,
                        "expires_at": token.expires_at,
                        "current": token.pk == request.auth.pk,
                    }
                    for token in rows[:size]
                ],
                "has_more": more,
                "next_page": page + 1 if more else None,
            }
        )
        response["Cache-Control"] = "private, no-store"
        return response


class LoginSessionRevokeView(ControlPlaneAuthenticatedView):
    """Revoke another login session without modifying management credentials."""

    @extend_schema(request=None, responses={204: None})
    @transaction.atomic
    def post(self, request, session_id):
        _require_dashboard_session(request)
        # Serialize account-level changes and prevent two concurrent requests
        # from using a session revoked by the other request.
        user = (
            User.objects.select_for_update()
            .filter(
                pk=request.user.pk,
                is_active=True,
            )
            .first()
        )
        if user is None:
            raise PermissionDenied("Sign in again to manage your sessions.")
        active = _active_sessions(user, timezone.now()).select_for_update(of=("self",))
        if active.filter(pk=request.auth.pk).first() is None:
            raise PermissionDenied("Sign in again to manage your sessions.")
        if session_id == request.auth.pk:
            raise PermissionDenied("Use sign out to end the current session.")
        session = get_object_or_404(active, pk=session_id)
        session.revoke()
        response = Response(status=status.HTTP_204_NO_CONTENT)
        response["Cache-Control"] = "private, no-store"
        return response
