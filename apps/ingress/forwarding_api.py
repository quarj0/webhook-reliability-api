"""Authenticated local preview sessions; no public ingestion or history endpoint."""

from contextlib import suppress
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, AuthenticationFailed
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.webhooks.models import Project

from .go_preview import PreviewUnavailable, preview_command
from .local_forwarding import (
    BATCH_SIZE,
    IDLE_SECONDS,
    LEASE_SECONDS,
    MAX_ATTEMPTS,
    MAX_PAYLOAD_BYTES,
    MAX_SESSIONS,
    active_sessions,
    encoded_envelope,
    envelope,
)
from .models import IncomingSource, LocalForwardingSession


class SessionLimit(APIException):
    status_code = 409
    default_detail = "Local session capacity reached or another poll is active."


class SessionStopped(APIException):
    status_code = 410
    default_detail = "Local session expired or revoked. Start a new session."


class ForwardingThrottle(UserRateThrottle):
    rate = "120/min"
    scope = "local_forwarding"


class SessionInput(serializers.Serializer):
    source_id = serializers.UUIDField()
    ttl_seconds = serializers.IntegerField(min_value=60, max_value=3600, default=3600)


class PollInput(serializers.Serializer):
    wait_seconds = serializers.IntegerField(min_value=0, max_value=0, default=0)


class LocalSessionMetadata(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    source_id = serializers.UUIDField(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)


class LocalSessionCreated(LocalSessionMetadata):
    max_payload_bytes = serializers.IntegerField(read_only=True)


class LocalSessionList(serializers.Serializer):
    sessions = LocalSessionMetadata(many=True, read_only=True)


class LocalEventEnvelope(serializers.Serializer):
    id = serializers.UUIDField(
        read_only=True, help_text="Stable incoming message ID for deduplication."
    )
    source_id = serializers.UUIDField(read_only=True)
    type = serializers.CharField(max_length=160, read_only=True)
    received_at = serializers.DateTimeField(read_only=True)
    data = serializers.DictField(
        child=serializers.JSONField(),
        read_only=True,
        help_text="Original parsed JSON object, without provider headers.",
    )


class LocalEventOffer(serializers.Serializer):
    event = LocalEventEnvelope(read_only=True)
    attempt = serializers.IntegerField(min_value=1, max_value=MAX_ATTEMPTS, read_only=True)


class LocalSessionBatch(serializers.Serializer):
    events = serializers.ListField(
        child=LocalEventOffer(),
        read_only=True,
        max_length=BATCH_SIZE,
        help_text="Empty when no verified events are currently available.",
    )


class LocalSessionAcknowledged(serializers.Serializer):
    acknowledged = serializers.BooleanField(read_only=True)


class LocalSessionRevoked(serializers.Serializer):
    revoked = serializers.BooleanField(read_only=True)


class LocalSessionError(serializers.Serializer):
    detail = serializers.CharField(read_only=True)


class LocalSessionStoppedError(LocalSessionError):
    reason = serializers.ChoiceField(
        choices=["expired", "revoked", "queue_full", "payload_too_large", "delivery_limit"],
        read_only=True,
    )


class LocalSessionInputError(serializers.Serializer):
    # DRF field validation returns arrays of messages keyed by invalid fields;
    # malformed JSON instead returns a top-level detail string.
    source_id = serializers.ListField(child=serializers.CharField(), required=False)
    ttl_seconds = serializers.ListField(child=serializers.CharField(), required=False)
    wait_seconds = serializers.ListField(child=serializers.CharField(), required=False)
    non_field_errors = serializers.ListField(child=serializers.CharField(), required=False)
    detail = serializers.CharField(required=False)


LOCAL_ACCESS_ERRORS = {
    401: LocalSessionError,
    403: LocalSessionError,
    404: LocalSessionError,
    429: LocalSessionError,
}


def project_for(request, project_id):
    if not (settings.WEBHOOK_INGRESS_ENABLED and settings.WEBHOOK_LOCAL_FORWARDING_ENABLED):
        raise Http404
    project, member = get_project_membership(request.user, project_id)
    require_role(member, AccountMembership.Role.DEVELOPER)
    return project


def recheck_project(request, project_id, *, user_id, token_id):
    """Reauthenticate the original bearer after potentially blocking locks.

    Do not touch token usage or lock unrelated identity rows while holding
    project/source/session locks.
    """
    authenticated = ControlPlaneTokenAuthentication().authenticate(
        request, touch_last_used=False,
    )
    if authenticated is None:
        raise AuthenticationFailed("Invalid or expired control-plane token.")
    user, token = authenticated
    if (user.pk, token.pk) != (user_id, token_id):
        raise AuthenticationFailed("Control-plane identity changed.")
    request.user, request.auth = user, token
    return project_for(request, project_id)


def session_for(request, project_id, session_id, *, lock=False, allow_stopped=False):
    # Recheck token, MFA, role, source and project on every request.
    user_id, token_id = request.user.pk, request.auth.pk
    project = recheck_project(request, project_id, user_id=user_id, token_id=token_id)
    query = LocalForwardingSession.objects.select_related("source")
    if lock:
        query = query.select_for_update()
    session = get_object_or_404(
        query,
        pk=session_id,
        source__project=project,
        control_token=request.auth,
        source__is_active=True,
    )
    project = recheck_project(request, project_id, user_id=user_id, token_id=token_id)
    if session.source.project_id != project.pk or session.control_token_id != request.auth.pk:
        raise Http404
    if session.source.uses_go != session.go_preview and not allow_stopped:
        raise Http404
    now = timezone.now()
    if not allow_stopped and (
        session.revoked_at
        or session.expires_at <= now
        or session.last_seen_at <= now - timedelta(seconds=IDLE_SECONDS)
    ):
        raise SessionStopped(
            {"detail": "Local session stopped.", "reason": session.stop_reason or "expired"}
        )
    return session


class ForwardingView(ControlPlaneAuthenticatedView):
    throttle_classes = [ForwardingThrottle]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response


class LocalSessionListView(ForwardingView):
    @extend_schema(
        request=SessionInput,
        responses={
            201: LocalSessionCreated,
            400: LocalSessionInputError,
            409: LocalSessionError,
            **LOCAL_ACCESS_ERRORS,
        },
        description="Start a temporary source-scoped preview using the creating Control token.",
    )
    def post(self, request, project_id):
        user_id, token_id = request.user.pk, request.auth.pk
        project = project_for(request, project_id)
        data = SessionInput(data=request.data)
        data.is_valid(raise_exception=True)
        with transaction.atomic():
            # Serialize session creation across every source in this project.
            Project.objects.select_for_update().get(pk=project.pk)
            source = get_object_or_404(
                IncomingSource.objects.select_for_update(),
                pk=data.validated_data["source_id"], project=project, is_active=True,
            )
            project = recheck_project(request, project_id, user_id=user_id, token_id=token_id)
            if source.project_id != project.pk or (
                source.uses_go and not project.django_admission_epoch
            ):
                raise Http404
            now = timezone.now()
            if active_sessions(now).filter(source__project=project).count() >= MAX_SESSIONS:
                raise SessionLimit()
            session = LocalForwardingSession.objects.create(
                source=source, go_preview=source.uses_go,
                control_token=request.auth,
                expires_at=min(
                    request.auth.expires_at,
                    now + timedelta(seconds=data.validated_data["ttl_seconds"]),
                ),
            )
            if session.go_preview:
                preview_command(project, session, "start")
        return Response(
            {
                "id": str(session.pk),
                "expires_at": session.expires_at,
                "source_id": str(source.pk),
                "max_payload_bytes": MAX_PAYLOAD_BYTES,
            },
            status=201,
        )

    @extend_schema(
        responses={200: LocalSessionList, **LOCAL_ACCESS_ERRORS},
        description="List active sessions for this project and the current creating Control token.",
    )
    def get(self, request, project_id):
        user_id, token_id = request.user.pk, request.auth.pk
        project = project_for(request, project_id)
        sessions = list(active_sessions(timezone.now()).filter(
            source__project=project, control_token=request.auth,
            source__is_active=True,
        ).select_related("source"))
        sessions = [s for s in sessions if s.source.uses_go == s.go_preview]
        recheck_project(request, project_id, user_id=user_id, token_id=token_id)
        return Response(
            {
                "sessions": [
                    {"id": str(s.pk), "source_id": str(s.source_id), "expires_at": s.expires_at}
                    for s in sessions
                ]
            }
        )


class LocalSessionRevokeView(ForwardingView):
    @extend_schema(
        request=None,
        responses={200: LocalSessionRevoked, **LOCAL_ACCESS_ERRORS},
        description="Idempotently revoke a session. No request body is required or consumed.",
    )
    def post(self, request, project_id, session_id):
        with transaction.atomic():
            session = session_for(request, project_id, session_id, lock=True, allow_stopped=True)
            session.revoked_at = timezone.now()
            session.stop_reason = "revoked"
            session.save(update_fields=["revoked_at", "stop_reason"])
        if session.go_preview:
            with suppress(SessionStopped, PreviewUnavailable, SessionLimit):
                preview_command(session.source.project, session, "revoke")
        return Response({"revoked": True})


class LocalSessionPollView(ForwardingView):
    @extend_schema(
        request=PollInput,
        responses={
            200: LocalSessionBatch,
            400: LocalSessionInputError,
            409: LocalSessionError,
            410: LocalSessionStoppedError,
            **LOCAL_ACCESS_ERRORS,
        },
        description="Return up to five new verified events immediately. "
        "Authentication and session state are rechecked on every request.",
    )
    def post(self, request, project_id, session_id):
        data = PollInput(data=request.data)
        data.is_valid(raise_exception=True)
        # Gunicorn's synchronous API workers cannot be held by idle long polls.
        # Session row locking serializes offers; the CLI paces empty polls.
        with transaction.atomic():
            session = session_for(request, project_id, session_id, lock=True)
            now = timezone.now()
            # Refuse any old lease still held during a rolling upgrade.
            if session.poll_until > now:
                raise SessionLimit()
            session.last_seen_at = now
            session.save(update_fields=["last_seen_at"])
            if session.go_preview:
                return Response(preview_command(session.source.project, session, "poll"))
            pending = list(
                session.deliveries.filter(
                    acknowledged_at__isnull=True, available_at__lte=now
                )
                .select_related("message")
                .order_by("pk")[:BATCH_SIZE]
            )
            stopped = bool(pending) and any(
                delivery.attempts >= MAX_ATTEMPTS
                or len(encoded_envelope(delivery.message)) > MAX_PAYLOAD_BYTES
                for delivery in pending
            )
            events = []
            if stopped:
                session.revoked_at, session.stop_reason = now, "delivery_limit"
                session.save(update_fields=["revoked_at", "stop_reason"])
            else:
                for delivery in pending:
                    delivery.attempts += 1
                    delivery.available_at = now + timedelta(seconds=LEASE_SECONDS)
                    delivery.save(update_fields=["attempts", "available_at"])
                    events.append(
                        {"event": envelope(delivery.message), "attempt": delivery.attempts}
                    )
        if stopped:
            raise SessionStopped(
                {"detail": "Local session stopped.", "reason": "delivery_limit"}
            )
        return Response({"events": events})


class LocalSessionAckView(ForwardingView):
    @extend_schema(
        request=None,
        responses={
            200: LocalSessionAcknowledged,
            410: LocalSessionStoppedError,
            **LOCAL_ACCESS_ERRORS,
        },
        description="Idempotently acknowledge an offered event after local HTTP 2xx. "
        "No request body is required or consumed.",
    )
    def post(self, request, project_id, session_id, message_id):
        with transaction.atomic():
            session = session_for(request, project_id, session_id, lock=True)
            if session.go_preview:
                return Response(preview_command(session.source.project, session, "ack", message_id))
            delivery = get_object_or_404(session.deliveries, message_id=message_id, attempts__gt=0)
            if not delivery.acknowledged_at:
                delivery.acknowledged_at = timezone.now()
                delivery.save(update_fields=["acknowledged_at"])
        return Response({"acknowledged": True})
