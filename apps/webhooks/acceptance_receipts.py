"""Payload-free receipts for retained idempotency after log expiry."""

import hashlib
import json
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import AcceptanceReceipt


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def payload_digest(event_type, payload):
    return _digest(json.dumps(
        [event_type, payload], sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    ))


def active_receipts(project_id, key):
    return AcceptanceReceipt.objects.filter(
        project_id=project_id, key_digest=_digest(key), expires_at__gt=timezone.now(),
    )


def archive_receipts(project_id, events, now):
    expires_at = now + timedelta(days=settings.WEBHOOK_OUTBOUND_RECEIPT_RETENTION_DAYS)
    AcceptanceReceipt.objects.bulk_create(
        [
            AcceptanceReceipt(
                project_id=project_id,
                destination_id=event.endpoint_id,
                key_digest=_digest(event.idempotency_key),
                payload_digest=payload_digest(event.event_type, event.payload),
                event_id=event.id, event_type=event.event_type, status=event.status,
                expires_at=expires_at,
            )
            for event in events
            if event.idempotency_key
        ],
        update_conflicts=True,
        unique_fields=["project", "key_digest", "destination_id"],
        update_fields=["payload_digest", "event_id", "event_type", "status", "expires_at"],
    )


def compact_receipt(receipt):
    return {
        "id": str(receipt.event_id),
        "endpoint": str(receipt.destination_id),
        "event_type": receipt.event_type,
        "status": receipt.status,
    }
