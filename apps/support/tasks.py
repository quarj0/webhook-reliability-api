"""Durable notification outbox using the existing Resend sender and Celery."""

import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .mail import StaleGuestNotice, send_support_mail

logger = logging.getLogger(__name__)


def reply_notification_body(ticket, content):
    """In-app replies notify; email escalations deliver the actual reply."""
    if ticket.in_app and not ticket.email_required:
        return (
            "A support reply is available in your Hookstride Support inbox. Reference: "
            + ticket.reference
        )
    return "Ticket " + ticket.reference + "\n\n" + content


def new_notification(ticket, kind, recipient, subject, body):
    from .models import SupportEmailOutbox

    return SupportEmailOutbox.objects.create(
        ticket=ticket, kind=kind, recipient=recipient, subject=subject, body=body
    )


def enqueue_notifications():
    try:
        deliver_support_outbox.delay()
    except Exception:
        # The persisted outbox is retried by Celery Beat.
        logger.warning("Support notification task could not be queued")


@shared_task
def deliver_support_outbox():
    from .models import SupportEmailOutbox

    if not settings.RESEND_API_KEY or not (
        getattr(settings, "SUPPORT_EMAIL_FROM", "") or settings.AUTH_EMAIL_FROM
    ):
        return 0
    sent = 0
    pending = list(
        SupportEmailOutbox.objects.filter(
            sent_at__isnull=True,
            failed_at__isnull=True,
            next_attempt_at__lte=timezone.now(),
        )
        .order_by("next_attempt_at", "created_at")
        .values_list("pk", flat=True)[:25]
    )
    for notice_id in pending:
        with transaction.atomic():
            # Prevent overlapping Beat/workers from sending duplicate notices.
            notice = (
                SupportEmailOutbox.objects.select_for_update(skip_locked=True)
                .filter(pk=notice_id, sent_at__isnull=True, failed_at__isnull=True)
                .first()
            )
            if notice is None:
                continue
            try:
                send_support_mail(notice)
            except StaleGuestNotice:
                notice.failed_at = timezone.now()
                notice.save(update_fields=["failed_at"])
                continue
            except Exception:
                notice.attempt_count += 1
                now = timezone.now()
                if notice.attempt_count >= 8:
                    # Keep the record for staff inspection, but stop retrying
                    # an invalid recipient indefinitely.
                    notice.failed_at = now
                    notice.save(update_fields=["attempt_count", "failed_at"])
                    logger.warning("Support email exhausted retry attempts")
                else:
                    retry_minutes = min(2 ** notice.attempt_count, 360)
                    notice.next_attempt_at = now + timedelta(minutes=retry_minutes)
                    notice.save(update_fields=["attempt_count", "next_attempt_at"])
                    logger.warning("Support email deferred for retry")
                continue
            notice.sent_at = timezone.now()
            notice.save(update_fields=["sent_at"])
            sent += 1
    return sent


@shared_task
def prune_support_conversations():
    """Remove aged chats not attached to a support ticket."""
    from .models import SupportConversation

    cutoff = timezone.now() - timedelta(
        days=settings.SUPPORT_CONVERSATION_RETENTION_DAYS
    )
    expired = SupportConversation.objects.filter(
        updated_at__lt=cutoff, supportticket__isnull=True
    )
    deleted, _ = expired.delete()
    return deleted
