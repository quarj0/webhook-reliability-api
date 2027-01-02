"""Isolated, bounded preview queue. Never schedule a destination or meter usage."""

import json
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import LocalForwardingDelivery, LocalForwardingSession

MAX_PAYLOAD_BYTES = 64 * 1024
MAX_PENDING = 256
MAX_SESSIONS = 3  # per project, shared across connections and users
BATCH_SIZE = 5
MAX_ATTEMPTS = 20
IDLE_SECONDS = 120
LEASE_SECONDS = 60


def envelope(message):
    # No upstream headers/signatures or credentials. This is a new local-only
    # JSON contract, NOT an authentic provider-signed request.
    return {
        "id": str(message.pk),
        "source_id": str(message.source_id),
        "type": message.event_type,
        "received_at": message.created_at.isoformat(),
        "data": message.payload,
    }


def encoded_envelope(message):
    return json.dumps(envelope(message), ensure_ascii=True, separators=(",", ":")).encode()


def active_sessions(now):
    return LocalForwardingSession.objects.filter(
        revoked_at__isnull=True,
        expires_at__gt=now,
        last_seen_at__gt=now - timedelta(seconds=IDLE_SECONDS),
    )


def enqueue_verified_message(message):
    """Called only for a new, verified and authorized ingress transaction.

    Do not read history to populate a session. Duplicate ingress and redispatch
    never call this function. Lock session rows in a stable order for bursts.
    Queue overflow terminates a preview explicitly rather than silently dropping.
    """
    if not settings.WEBHOOK_LOCAL_FORWARDING_ENABLED:
        return
    now = timezone.now()
    sessions = (
        active_sessions(now)
        .filter(source=message.source, go_preview=False, created_at__lte=message.created_at)
        .select_for_update()
        .order_by("pk")
    )
    with transaction.atomic():
        for session in sessions:
            reason = ""
            if len(encoded_envelope(message)) > MAX_PAYLOAD_BYTES:
                reason = "payload_too_large"
            elif session.deliveries.filter(acknowledged_at__isnull=True).count() >= MAX_PENDING:
                reason = "queue_full"
            if reason:
                session.revoked_at, session.stop_reason = now, reason
                session.save(update_fields=["revoked_at", "stop_reason"])
            else:
                LocalForwardingDelivery.objects.get_or_create(session=session, message=message)


def prune_expired_sessions():
    """Delete at most 500 stopped previews; skip sessions locked by ingestion or polling."""
    now = timezone.now()
    with transaction.atomic():
        ids = list(
            LocalForwardingSession.objects.filter(
                Q(revoked_at__isnull=False)
                | Q(expires_at__lte=now)
                | Q(last_seen_at__lte=now - timedelta(seconds=IDLE_SECONDS))
            )
            .select_for_update(skip_locked=True)
            .order_by("expires_at", "pk")
            .values_list("pk", flat=True)[:500]
        )
        LocalForwardingSession.objects.filter(pk__in=ids).delete()
    return len(ids)
