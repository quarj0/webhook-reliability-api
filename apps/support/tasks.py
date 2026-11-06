"""Durable notification outbox using the existing Resend sender and Celery."""

import logging

from celery import shared_task
from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.security.passwordless import _mail

from .models import SupportTicket

logger = logging.getLogger(__name__)


class SupportNotification(models.Model):
    """Defined in the support app; loaded from models.py for ORM registration."""

    class Meta:
        abstract = True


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

    if not settings.RESEND_API_KEY or not settings.AUTH_EMAIL_FROM:
        return 0
    sent = 0
    for notice in SupportEmailOutbox.objects.filter(sent_at__isnull=True).order_by(
        "created_at"
    )[:25]:
        try:
            _mail(notice.recipient, notice.subject, notice.body)
        except Exception:
            logger.warning("Support email sending failed; queued for retry")
            continue
        SupportEmailOutbox.objects.filter(pk=notice.pk, sent_at__isnull=True).update(
            sent_at=timezone.now()
        )
        sent += 1
    return sent
