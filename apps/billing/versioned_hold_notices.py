"""Same-database expiry receipt transfer and owner-only nonbillable notification."""

import hashlib
import logging
from datetime import timedelta
from uuid import uuid4

import httpx
from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.billing.credit_hold_notices import verified_owner
from apps.billing.models import VersionedCreditHoldExpiryNotice, VersionedHoldNoticeHealth
from apps.webhooks.models import Account

logger = logging.getLogger(__name__)
NOTICE_BATCH = 30
SEND_BATCH = 8
# Bounded immutable batches; no assumption that a closed bucket cannot get
# a later committed expiry or has at most the concurrent hold capacity.
MAX_BATCH_RECEIPTS = 250


def notification_target():
    if connection.vendor != "postgresql":
        return None
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regclass('hookstride_data.versioned_hold_expiry_notice') IS NOT NULL",
        )
        if not cursor.fetchone()[0]:
            return None
        cursor.execute("SELECT hookstride_data.versioned_hold_notice_private()")
        if cursor.fetchone()[0] is not True:
            return None
        cursor.execute(
            """SELECT r.target_id,r.runtime_manifest_digest,
                          r.commissioning_until>clock_timestamp()
               FROM hookstride_data.event_plan_hold_runtime r
               JOIN hookstride_data.workspace_escrow_authority a ON a.singleton AND a.id=r.target_id
               WHERE r.singleton""",
        )
        return cursor.fetchone()


def transfer_versioned_hold_notices(target_id):
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT bucket,workspace_id FROM hookstride_data.versioned_hold_expiry_notice
               WHERE target_id=%s AND notified_at IS NULL
                 AND bucket<date_bin(interval '5 minutes',
                    clock_timestamp()-interval '1 minute','2000-01-01'::timestamptz)
               ORDER BY bucket,workspace_id,hold_id LIMIT %s""",
            (target_id,NOTICE_BATCH*10),
        )
        due=list(dict.fromkeys(cursor.fetchall()))[:NOTICE_BATCH]
    for bucket,workspace_id in due:
        with transaction.atomic(),connection.cursor() as cursor:
            # Source account first. Target lock is NOWAIT, so account erasure,
            # financial transitions and an expiry worker cannot deadlock.
            active=Account.objects.select_for_update().filter(pk=workspace_id).values_list(
                "is_active",flat=True,
            ).first() is True
            cursor.execute(
                """SELECT hold_id,expired_outbound_events,expired_inbound_notifications,
                          expired_routed_items
                   FROM hookstride_data.versioned_hold_expiry_notice
                   WHERE target_id=%s AND workspace_id=%s AND bucket=%s AND notified_at IS NULL
                   ORDER BY hold_id LIMIT %s FOR UPDATE NOWAIT""",
                (target_id,workspace_id,bucket,MAX_BATCH_RECEIPTS),
            )
            rows=cursor.fetchall()
            if not rows:
                continue
            counts=tuple(sum(row[index] for row in rows) for index in (1,2,3))
            digest=hashlib.sha256(",".join(
                f"{hold}:{outbound}:{inbound}:{routed}"
                for hold,outbound,inbound,routed in rows
            ).encode()).hexdigest()
            disposition="outbox" if active else "no_active_account"
            if active:
                notice,_=VersionedCreditHoldExpiryNotice.objects.get_or_create(
                    workspace_id=workspace_id,target_id=target_id,batch_digest=digest,
                    defaults={
                        "receipt_count":len(rows),"bucket":bucket,
                        "expired_outbound_events":counts[0],
                        "expired_inbound_notifications":counts[1],
                        "expired_routed_items":counts[2],
                    },
                )
                if (notice.bucket,notice.receipt_count,notice.expired_outbound_events,
                    notice.expired_inbound_notifications,notice.expired_routed_items) != (
                        bucket,len(rows),*counts,
                    ):
                    raise RuntimeError("Versioned expiry notice changed after publication.")
            cursor.execute(
                """UPDATE hookstride_data.versioned_hold_expiry_notice
                   SET notified_at=clock_timestamp(),batch_digest=%s,disposition=%s
                   WHERE target_id=%s AND workspace_id=%s AND bucket=%s
                     AND hold_id=ANY(%s::uuid[]) AND notified_at IS NULL""",
                (digest,disposition,target_id,workspace_id,bucket,[row[0] for row in rows]),
            )
            if cursor.rowcount!=len(rows):
                raise RuntimeError("Versioned expiry receipt transfer changed.")


def recipient_digest(owner):
    return hashlib.sha256(
        f"{owner.pk}\x00{owner.email.strip()}".encode(),
    ).hexdigest()


def pin_recipient(notice_id,token):
    """Bind the first provider attempt to one exact verified recipient."""
    with transaction.atomic():
        row=VersionedCreditHoldExpiryNotice.objects.select_for_update().filter(
            pk=notice_id,claim_token=token,sent_at__isnull=True,abandoned_at__isnull=True,
        ).first()
        if row is None:
            return None
        owner=verified_owner(row.workspace_id)
        if owner is None:
            return None
        digest=recipient_digest(owner)
        if row.recipient_digest and row.recipient_digest!=digest:
            # An uncertain previous send cannot be reissued to a different
            # owner. Retain the immutable receipt for operational review.
            row.abandoned_at=timezone.now()
            row.claim_token=None
            row.save(update_fields=["abandoned_at","claim_token"])
            return None
        if not row.recipient_digest:
            row.recipient_digest=digest
            row.save(update_fields=["recipient_digest"])
        return digest


def current_recipient(notice_id,token,digest):
    # Re-read both the active owner and current send claim immediately before
    # provider submission; no stale owner object or transaction across I/O.
    row=VersionedCreditHoldExpiryNotice.objects.filter(
        pk=notice_id,claim_token=token,recipient_digest=digest,
        sent_at__isnull=True,abandoned_at__isnull=True,
    ).first()
    if row is None:
        return None
    owner=verified_owner(row.workspace_id)
    if owner is None or recipient_digest(owner)!=digest:
        return None
    return owner


def _send(notice, owner):
    response=httpx.post(
        "https://api.resend.com/emails",
        headers={
            "Authorization":"Bearer "+settings.RESEND_API_KEY,
            "Idempotency-Key":f"hookstride-versioned-hold-{notice.pk}",
        },
        json={
            "from":settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM,
            "to":[owner.email.strip()],
            "subject":"Hookstride: held events expired while waiting for credits",
            "text":(
                f"{notice.expired_outbound_events} outbound event(s) and "
                f"{notice.expired_inbound_notifications} inbound notification(s) expired "
                "while waiting for credits, with "
                f"{notice.expired_routed_items} delivery item(s).\n\n"
                "They were not delivered or charged. Their payloads were removed. "
                "Replenishing credits will not deliver those expired events. "
                "Review your Delivery Inspector and Billing settings before sending again.\n\n"
                "No payment was initiated, and this notice contains no webhook content."
            ),
        },timeout=5,
    )
    response.raise_for_status()


def dispatch_versioned_hold_notices():
    if not settings.RESEND_API_KEY or not (settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM):
        return 0
    try:
        target=notification_target()
        if target is None:
            return 0
        transfer_versioned_hold_notices(target[0])
    except (DatabaseError,RuntimeError):
        logger.warning("Versioned hold expiry transfer unavailable; will retry")
        return 0
    now=timezone.now()
    due=list(VersionedCreditHoldExpiryNotice.objects.filter(
        sent_at__isnull=True,abandoned_at__isnull=True,next_attempt_at__lte=now,
    ).order_by("next_attempt_at","pk").values_list("pk",flat=True)[:SEND_BATCH])
    sent=0
    failed=False
    for pk in due:
        token=uuid4()
        claimed=timezone.now()
        with transaction.atomic():
            notice=VersionedCreditHoldExpiryNotice.objects.select_for_update().filter(
                pk=pk,sent_at__isnull=True,abandoned_at__isnull=True,next_attempt_at__lte=claimed,
            ).first()
            if notice is None:
                continue
            if not Account.objects.filter(pk=notice.workspace_id,is_active=True).exists():
                notice.abandoned_at=claimed
                notice.save(update_fields=["abandoned_at"])
                continue
            if notice.attempts>=5:
                notice.abandoned_at=claimed
                notice.save(update_fields=["abandoned_at"])
                failed=True
                continue
            notice.attempts+=1
            notice.claim_token=token
            notice.next_attempt_at=claimed+timedelta(minutes=3)
            notice.save(update_fields=["attempts","claim_token","next_attempt_at"])
        digest=pin_recipient(pk,token)
        owner=current_recipient(pk,token,digest) if digest else None
        if owner is None:
            failed=True
            continue
        try:
            _send(notice,owner)
        except (httpx.HTTPError,ValueError):
            failed=True
            logger.warning("Versioned hold expiry notice delivery unavailable; will retry")
            continue
        sent+=VersionedCreditHoldExpiryNotice.objects.filter(
            pk=pk,claim_token=token,sent_at__isnull=True,abandoned_at__isnull=True,
        ).update(sent_at=timezone.now(),claim_token=None)
    if not failed and target[2] is True:
        VersionedHoldNoticeHealth.objects.update_or_create(
            pk=1,defaults={"target_id":target[0],"runtime_manifest_digest":target[1],
                           "ready_at":timezone.now()},
        )
    else:
        VersionedHoldNoticeHealth.objects.filter(pk=1).delete()
    # Retain unsent outboxes; clean only completed/abandoned operational history.
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT n.id FROM public.billing_versionedcreditholdexpirynotice n
               WHERE greatest(n.sent_at,n.abandoned_at)<clock_timestamp()-interval '90 days'
                 AND NOT EXISTS(SELECT FROM hookstride_data.versioned_hold_expiry_notice r
                   WHERE r.target_id=n.target_id AND r.workspace_id=n.workspace_id
                     AND r.batch_digest=n.batch_digest AND r.disposition='outbox')
               ORDER BY n.bucket,n.id LIMIT 100""",
        )
        old=[row[0] for row in cursor.fetchall()]
    VersionedCreditHoldExpiryNotice.objects.filter(pk__in=old).delete()
    with connection.cursor() as cursor:
        cursor.execute(
            """DELETE FROM hookstride_data.versioned_hold_expiry_notice n USING (
                 SELECT hold_id FROM hookstride_data.versioned_hold_expiry_notice
                 WHERE notified_at<clock_timestamp()-interval '30 days'
                 ORDER BY notified_at,hold_id LIMIT 100
               ) retired WHERE n.hold_id=retired.hold_id""",
        )
    return sent
