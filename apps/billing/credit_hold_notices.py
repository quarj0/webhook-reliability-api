"""Owner-only billing continuity mail. No plan check or notification charge."""

import logging
from datetime import timedelta
from uuid import uuid4

import httpx
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.billing.models import CreditHoldExpiryNotice, CreditHoldNotificationHealth
from apps.controlplane.models import AccountMembership
from apps.webhooks.models import Account

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 5
MAX_BATCH = 10


def notification_ready(now=None):
    now = now or timezone.now()
    return CreditHoldNotificationHealth.objects.filter(
        pk=1, ready_at__gte=now - timedelta(minutes=3),
    ).exists()


def verified_owner(workspace):
    owners = list(AccountMembership.objects.select_related("user").filter(
        account_id=workspace, role=AccountMembership.Role.OWNER, is_active=True,
        account__is_active=True, user__is_active=True,
    )[:2])
    if len(owners) != 1:
        return None
    owner = owners[0].user
    email = (owner.email or "").strip()
    if not email or email.casefold() != owner.username.casefold():
        return None
    return owner


def _send(notice, owner):
    # Resend's idempotency key is stable for the same logical notice and
    # verified recipient. Retry does not create a billing debit.
    response = httpx.post(
        "https://api.resend.com/emails",
        headers={
            "Authorization": "Bearer " + settings.RESEND_API_KEY,
            "Idempotency-Key": f"hookstride-credit-hold-{notice.pk}-{owner.pk}",
        },
        json={
            "from": settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM,
            "to": [owner.email.strip()],
            "subject": "Hookstride: events expired while waiting for credits",
            "text": (
                f"{notice.expired_units} event unit(s) waiting for credits expired, including "
                f"{notice.expired_routed_items} routed delivery item(s).\n\n"
                "They were not delivered or charged. Their payloads were removed. "
                "Replenishing credits now will not deliver expired events. "
                "Review your Delivery Inspector and Billing settings before sending again.\n\n"
                "No payment was initiated, and this notice contains no webhook content."
            ),
        },
        timeout=5,
    )
    response.raise_for_status()


def dispatch_credit_hold_notices():
    now = timezone.now()
    if not settings.RESEND_API_KEY or not (settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM):
        return 0
    CreditHoldNotificationHealth.objects.update_or_create(pk=1, defaults={"ready_at": now})
    due = list(CreditHoldExpiryNotice.objects.filter(
        sent_at__isnull=True, abandoned_at__isnull=True, next_attempt_at__lte=now,
    ).order_by("next_attempt_at", "pk").values_list("pk", flat=True)[:MAX_BATCH])
    sent = 0
    for pk in due:
        token = uuid4()
        claimed = timezone.now()
        with transaction.atomic():
            notice = CreditHoldExpiryNotice.objects.select_for_update().filter(
                pk=pk, sent_at__isnull=True, abandoned_at__isnull=True,
                next_attempt_at__lte=claimed,
            ).first()
            if notice is None:
                continue
            # Do not email a removed owner after workspace erasure or transfer.
            if not Account.objects.filter(pk=notice.workspace_id, is_active=True).exists():
                notice.abandoned_at = claimed
                notice.save(update_fields=["abandoned_at"])
                continue
            if notice.attempts >= MAX_ATTEMPTS:
                notice.abandoned_at = claimed
                notice.save(update_fields=["abandoned_at"])
                logger.warning("A credit-hold expiry notice could not be delivered after retries")
                continue
            notice.attempts += 1
            notice.claim_token = token
            notice.next_attempt_at = claimed + timedelta(minutes=3)
            notice.save(update_fields=["attempts", "claim_token", "next_attempt_at"])
        # Never keep a database transaction open while waiting for the provider.
        owner = verified_owner(notice.workspace_id)
        if owner is None:
            continue
        try:
            _send(notice, owner)
        except (httpx.HTTPError, ValueError):
            logger.warning("Credit-hold expiry notification delivery failed; will retry")
            continue
        sent += CreditHoldExpiryNotice.objects.filter(
            pk=pk, claim_token=token, sent_at__isnull=True, abandoned_at__isnull=True,
        ).update(sent_at=timezone.now(), claim_token=None)
    # Keep a limited operational history, independently from event receipts.
    old = list(CreditHoldExpiryNotice.objects.filter(
        bucket__lt=now - timedelta(days=90),
    ).order_by("bucket").values_list("pk", flat=True)[:100])
    CreditHoldExpiryNotice.objects.filter(pk__in=old).delete()
    return sent
