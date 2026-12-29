"""Owner-only billing continuity mail. No plan check or notification charge."""

import logging
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
from django.conf import settings
from django.db import DatabaseError, transaction
from django.db.models import F
from django.utils import timezone
from django.utils.crypto import salted_hmac

from apps.billing.models import CreditHoldExpiryNotice, CreditHoldNotificationHealth
from apps.controlplane.models import AccountMembership
from apps.webhooks.models import Account

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 5
MAX_BATCH = 10
HEARTBEAT_LIFETIME = timedelta(minutes=3)
PROVIDER_EVIDENCE_LIFETIME = timedelta(hours=24)
# Resend deduplicates an exact key for 24 hours. Leave a full hour of safety
# margin for a suspended worker, without inventing new attempt identities.
MAX_RETRY_AGE = timedelta(hours=23)


class MissingProviderReceipt(ValueError):
    """An apparent successful response provided no trackable email receipt."""


def _provider_identity():
    sender = settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM
    api_key = settings.RESEND_API_KEY
    if not api_key or not sender:
        return ""
    # This is a keyed, domain-separated evidence MAC, not a password hash.
    # Rotating either the integration or Django signing secret invalidates proof.
    return salted_hmac(
        "hookstride.credit-hold.notice-provider.v2",
        api_key.encode() + b"\x00" + sender.encode(),
        algorithm="sha256",
    ).hexdigest()


def notification_ready(now=None):
    identity = _provider_identity()
    if not identity:
        return False
    return worker_evidence_ready(now, expected=identity)


def worker_evidence_ready(now=None, *, expected=None):
    # Config-sync intentionally has no provider token. Require the notifier
    # and actual provider observation to attest the same nonempty identity.
    now = now or timezone.now()
    rows = CreditHoldNotificationHealth.objects.exclude(worker_identity="")
    if expected is not None:
        rows = rows.filter(worker_identity=expected)
    return rows.filter(
        pk=1,
        ready_at__lte=now,
        ready_at__gte=now - HEARTBEAT_LIFETIME,
        provider_identity=F("worker_identity"),
        provider_observed_at__lte=now,
        provider_observed_at__gte=now - PROVIDER_EVIDENCE_LIFETIME,
        provider_outage=False,
    ).exists()


def _record_tick(started_at, *, identity, provider_outage=None, heartbeat=True):
    # A slow older tick must neither clear a newer provider failure nor revoke
    # a newer recovery. Only the tiny DB observation update takes a row lock.
    if not identity or identity != _provider_identity():
        return
    with transaction.atomic():
        health, _ = CreditHoldNotificationHealth.objects.select_for_update().get_or_create(
            pk=1,
            defaults={
                "ready_at": started_at if heartbeat else started_at - 2 * HEARTBEAT_LIFETIME,
                "worker_identity": identity if heartbeat else "",
            },
        )
        changes = []
        if heartbeat and health.ready_at <= started_at:
            health.ready_at = started_at
            health.worker_identity = identity
            changes.extend(("ready_at", "worker_identity"))
        if provider_outage is not None and (
            health.provider_observed_at is None
            or health.provider_observed_at < started_at
            or (health.provider_observed_at == started_at and provider_outage)
        ):
            health.provider_observed_at = started_at
            health.provider_outage = provider_outage
            health.provider_identity = identity
            changes.extend(("provider_observed_at", "provider_outage", "provider_identity"))
        if changes:
            health.save(update_fields=changes)


def _systemic_provider_error(exc):
    # A bad individual recipient must not stop fresh holds for the whole
    # service. Transport failure, provider rate limits and rejected sender
    # credentials, unlike request-level validation, are service-wide evidence.
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (401, 403, 408, 429) or exc.response.status_code >= 500
    return isinstance(exc, (httpx.RequestError, MissingProviderReceipt))


def observe_alert_delivery(started_at, *, response=None, error=None):
    """Record the already-validated same-sender Resend result, never a worker tick."""
    from apps.alerts.transport import require_email_acceptance

    if error is None:
        if response is None:
            return
        try:
            require_email_acceptance(response)
        except (httpx.HTTPError, RuntimeError) as exc:
            error = exc
    if error is not None and not (
        _systemic_provider_error(error) or isinstance(error, RuntimeError)
    ):
        return
    try:
        _record_tick(
            started_at, identity=_provider_identity(), heartbeat=False,
            provider_outage=error is not None,
        )
    except DatabaseError:
        # Never retry an accepted alert because recording its evidence failed.
        logger.warning("Credit hold provider observation unavailable")


def verified_owner(workspace):
    owners = list(
        AccountMembership.objects.select_related("user").filter(
            account_id=workspace,
            role=AccountMembership.Role.OWNER,
            is_active=True,
            account__is_active=True,
            user__is_active=True,
        )[:2]
    )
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
    try:
        body = response.json()
        if UUID(body.get("id", "")).int == 0:
            raise ValueError("Blank receipt")
    except (AttributeError, TypeError, ValueError) as exc:
        raise MissingProviderReceipt("Notice acceptance was not confirmed") from exc


def dispatch_credit_hold_notices():
    now = timezone.now()
    identity = _provider_identity()
    if not identity:
        return 0
    due = list(
        CreditHoldExpiryNotice.objects.filter(
            sent_at__isnull=True,
            abandoned_at__isnull=True,
            next_attempt_at__lte=now,
        )
        .order_by("next_attempt_at", "pk")
        .values_list("pk", flat=True)[:MAX_BATCH]
    )
    sent = 0
    systemic_failure = False
    for pk in due:
        token = uuid4()
        claimed = timezone.now()
        with transaction.atomic():
            notice = (
                CreditHoldExpiryNotice.objects.select_for_update()
                .filter(
                    pk=pk,
                    sent_at__isnull=True,
                    abandoned_at__isnull=True,
                    next_attempt_at__lte=claimed,
                )
                .first()
            )
            if notice is None:
                continue
            # Do not email a removed owner after workspace erasure or transfer.
            if not Account.objects.filter(pk=notice.workspace_id, is_active=True).exists():
                notice.abandoned_at = claimed
                notice.save(update_fields=["abandoned_at"])
                continue
            first_attempt_at = notice.first_attempt_at
            if first_attempt_at is None and notice.attempts:
                # Rows from the old worker have no original claim timestamp.
                first_attempt_at = notice.bucket
            if notice.attempts >= MAX_ATTEMPTS or (
                first_attempt_at is not None and claimed >= first_attempt_at + MAX_RETRY_AGE
            ):
                notice.abandoned_at = claimed
                notice.save(update_fields=["abandoned_at"])
                logger.warning("A credit-hold expiry notice could not be delivered after retries")
                continue
            notice.attempts += 1
            notice.first_attempt_at = first_attempt_at or claimed
            notice.claim_token = token
            notice.next_attempt_at = claimed + timedelta(minutes=3)
            notice.save(
                update_fields=["attempts", "first_attempt_at", "claim_token", "next_attempt_at"],
            )
        # Never keep a database transaction open while waiting for the provider.
        owner = verified_owner(notice.workspace_id)
        if owner is None or identity != _provider_identity():
            continue
        try:
            _send(notice, owner)
        except (httpx.HTTPError, ValueError) as exc:
            if _systemic_provider_error(exc):
                systemic_failure = True
                _record_tick(now, identity=identity, provider_outage=True)
                logger.warning("Credit-hold notice provider unreachable; pending notices retained")
                # Do not burn the attempt limits on other pending owner
                # notifications in the same known service-wide outage.
                break
            logger.warning("Credit-hold expiry notification delivery failed; will retry")
            continue
        sent += CreditHoldExpiryNotice.objects.filter(
            pk=pk,
            claim_token=token,
            sent_at__isnull=True,
            abandoned_at__isnull=True,
        ).update(sent_at=timezone.now(), claim_token=None)
    # Keep a limited operational history, independently from event receipts.
    old = list(
        CreditHoldExpiryNotice.objects.filter(
            bucket__lt=now - timedelta(days=90),
        )
        .order_by("bucket")
        .values_list("pk", flat=True)[:100]
    )
    CreditHoldExpiryNotice.objects.filter(pk__in=old).delete()
    # An idle tick proves only that the worker ran, not that the provider has
    # recovered. A future successful notice can reopen the local health fence.
    _record_tick(
        now,
        identity=identity,
        provider_outage=None if systemic_failure or not sent else False,
    )
    return sent
