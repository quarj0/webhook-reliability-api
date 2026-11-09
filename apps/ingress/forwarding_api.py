"""Authenticated local preview sessions; no public ingestion or history endpoint."""

import time
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.webhooks.models import Project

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
    wait_seconds = serializers.IntegerField(min_value=0, max_value=15, default=15)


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
        help_text="An empty list when the bounded long poll times out.",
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


def session_for(request, project_id, session_id, *, lock=False, allow_stopped=False):
    # Repeat auth even within a long poll: token/MFA/role/source/project changes
    # must stop a pending response, not only the next HTTP request.
    request.user, request.auth = ControlPlaneTokenAuthentication().authenticate(request)
    project = project_for(request, project_id)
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
        project = project_for(request, project_id)
        data = SessionInput(data=request.data)
        data.is_valid(raise_exception=True)
        source = get_object_or_404(
            IncomingSource, pk=data.validated_data["source_id"], project=project, is_active=True
        )
        now = timezone.now()
        with transaction.atomic():
            # Serialize session creation across every source in this project.
            Project.objects.select_for_update().get(pk=project.pk)
            if active_sessions(now).filter(source__project=project).count() >= MAX_SESSIONS:
                raise SessionLimit()
            session = LocalForwardingSession.objects.create(
                source=source,
                control_token=request.auth,
                expires_at=min(
                    request.auth.expires_at,
                    now + timedelta(seconds=data.validated_data["ttl_seconds"]),
                ),
            )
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
        project = project_for(request, project_id)
        sessions = active_sessions(timezone.now()).filter(
            source__project=project, control_token=request.auth
        )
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
        description="Offer up to five new verified events with at-least-once leases. "
        "Authorization and session state are rechecked during the bounded long poll.",
    )
    def post(self, request, project_id, session_id):
        data = PollInput(data=request.data)
        data.is_valid(raise_exception=True)
        wait = data.validated_data["wait_seconds"]
        deadline = time.monotonic() + wait
        with transaction.atomic():
            session = session_for(request, project_id, session_id, lock=True)
            now = timezone.now()
            if session.poll_until > now:
                raise SessionLimit()
            lease = now + timedelta(seconds=wait + 2)
            session.poll_until = lease
            session.last_seen_at = now
            session.save(update_fields=["poll_until", "last_seen_at"])
        try:
            while True:
                with transaction.atomic():
                    session = session_for(request, project_id, session_id, lock=True)
                    now = timezone.now()
                    if session.poll_until != lease or now >= lease:
                        raise SessionLimit()
                    pending = list(
                        session.deliveries.filter(
                            acknowledged_at__isnull=True, available_at__lte=now
                        )
                        .select_related("message")
                        .order_by("pk")[:BATCH_SIZE]
                    )
                    if pending:
                        if any(
                            d.attempts >= MAX_ATTEMPTS
                            or len(encoded_envelope(d.message)) > MAX_PAYLOAD_BYTES
                            for d in pending
                        ):
                            session.revoked_at, session.stop_reason = now, "delivery_limit"
                            session.save(update_fields=["revoked_at", "stop_reason"])
                        else:
                            events = []
                            for delivery in pending:
                                delivery.attempts += 1
                                delivery.available_at = now + timedelta(seconds=LEASE_SECONDS)
                                delivery.save(update_fields=["attempts", "available_at"])
                                events.append(
                                    {
                                        "event": envelope(delivery.message),
                                        "attempt": delivery.attempts,
                                    }
                                )
                            return Response({"events": events})
                if pending:
                    raise SessionStopped(
                        {"detail": "Local session stopped.", "reason": "delivery_limit"}
                    )
                if time.monotonic() >= deadline:
                    return Response({"events": []})
                time.sleep(0.25)
        finally:
            LocalForwardingSession.objects.filter(pk=session_id, poll_until=lease).update(
                poll_until=timezone.now()
            )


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
            delivery = get_object_or_404(session.deliveries, message_id=message_id, attempts__gt=0)
            if not delivery.acknowledged_at:
                delivery.acknowledged_at = timezone.now()
                delivery.save(update_fields=["acknowledged_at"])
        return Response({"acknowledged": True})
