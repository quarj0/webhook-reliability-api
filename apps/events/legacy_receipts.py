"""Preserve outbound idempotency across a drained Django-to-Go handoff."""

import hashlib
from datetime import timedelta
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from psycopg.types.json import Jsonb

from apps.billing.go_escrow import GoEscrowConflict, _lock_target_workspace, _target_identity
from apps.events.django_admission import _locked_workspace_scope, _workspace_drain_counts
from apps.webhooks.acceptance_receipts import compact_receipt, payload_digest
from apps.webhooks.models import AcceptanceReceipt, Event


def stage_legacy_outbound_receipts(target, *, workspace_id, project_ids, epoch, expected_target_id):
    """Import retained hashes before activation; never create events or charge usage.

    The legacy digest is not Go's request fingerprint. Matching retries fail
    closed until the original retention deadline rather than risk redelivery.
    """
    scope = sorted({UUID(str(project_id)) for project_id in project_ids})
    if _target_identity(target) != UUID(str(expected_target_id)):
        raise GoEscrowConflict("Go target identity does not match.")
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        cursor.execute(
            """SELECT id FROM hookstride_data.projects WHERE id = ANY(%s)
               AND NOT active AND config_expires_at IS NOT NULL ORDER BY id FOR UPDATE""",
            (scope,),
        )
        if [row[0] for row in cursor.fetchall()] != scope:
            raise GoEscrowConflict("Go requires inactive managed projects.")
        with transaction.atomic(durable=True):
            projects = _locked_workspace_scope(workspace_id, scope, epoch)
            if any(project.django_admission_epoch != epoch for project in projects):
                raise GoEscrowConflict("Django admission is not frozen for this handoff.")
            if not _workspace_drain_counts(workspace_id).drained:
                raise GoEscrowConflict("Django delivery is not drained.")
            now = timezone.now()
            live_expiry = now + timedelta(days=settings.WEBHOOK_OUTBOUND_RECEIPT_RETENTION_DAYS)

            def write(project_id, destination_id, key_digest, digest, result, expiry):
                cursor.execute(
                    """INSERT INTO hookstride_data.acceptance_receipts
                       (project_id, scope, idempotency_key, fingerprint, result, expires_at)
                       VALUES (%s, %s, %s, %s, %s, %s)
                       ON CONFLICT (project_id, scope, idempotency_key) DO UPDATE SET
                           expires_at = GREATEST(
                               acceptance_receipts.expires_at, EXCLUDED.expires_at
                           )
                       WHERE acceptance_receipts.fingerprint = EXCLUDED.fingerprint
                         AND acceptance_receipts.result = EXCLUDED.result""",
                    (project_id, "legacy:" + key_digest, str(destination_id),
                     bytes.fromhex(digest), Jsonb([result]), expiry),
                )
                if cursor.rowcount != 1:
                    raise GoEscrowConflict("Conflicting historical acceptance receipt.")

            for receipt in AcceptanceReceipt.objects.filter(
                project_id__in=scope, expires_at__gt=now,
            ).iterator(chunk_size=250):
                write(receipt.project_id, receipt.destination_id, receipt.key_digest,
                      receipt.payload_digest, compact_receipt(receipt), receipt.expires_at)
            for event in Event.objects.filter(
                endpoint__project_id__in=scope, idempotency_key__isnull=False,
            ).exclude(idempotency_key="").select_related("endpoint").iterator(chunk_size=250):
                write(
                    event.endpoint.project_id, event.endpoint_id,
                    hashlib.sha256(event.idempotency_key.encode()).hexdigest(),
                    payload_digest(event.event_type, event.payload),
                    {"id": str(event.pk), "endpoint": str(event.endpoint_id),
                     "event_type": event.event_type, "status": event.status},
                    live_expiry,
                )
