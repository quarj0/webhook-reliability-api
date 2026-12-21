"""Retention for personal login-session metadata, not credential history."""

from celery import shared_task
from django.db.models import Q
from django.utils import timezone

from apps.controlplane.models import AccountEmailChange, ControlToken


@shared_task(ignore_result=True)
def prune_login_metadata():
    stale = ControlToken.objects.filter(login_metadata_source__isnull=False).filter(
        Q(expires_at__lte=timezone.now()) | Q(is_active=False) | Q(revoked_at__isnull=False)
    )
    ids = list(stale.order_by("expires_at", "pk").values_list("pk", flat=True)[:1000])
    return stale.filter(pk__in=ids).update(
        login_ip=None,
        login_device=None,
        login_metadata_source=None,
    )


@shared_task(ignore_result=True)
def prune_saml_proof_state():
    """Bound transient SAML proof retention across inactive workspaces."""
    from apps.security.models import (
        WorkspaceSAMLHandoff,
        WorkspaceSAMLReplayReceipt,
        WorkspaceSAMLTransaction,
    )

    now = timezone.now()
    deleted = 0
    for model in (WorkspaceSAMLHandoff, WorkspaceSAMLReplayReceipt, WorkspaceSAMLTransaction):
        stale = model.objects.filter(expires_at__lte=now)
        ids = list(stale.order_by("expires_at", "pk").values_list("pk", flat=True)[:1000])
        count, _ = stale.filter(pk__in=ids).delete()
        deleted += count
    return deleted


@shared_task(ignore_result=True)
def prune_backup_passkey_proofs():
    """Expire temporary challenges and encrypted unconfirmed replacement seeds."""
    from apps.security.models import RecoveryPasskeyChallenge

    stale = RecoveryPasskeyChallenge.objects.filter(expires_at__lte=timezone.now())
    ids = list(stale.order_by("expires_at", "pk").values_list("pk", flat=True)[:1000])
    count, _ = stale.filter(pk__in=ids).delete()
    return count


@shared_task(ignore_result=True)
def prune_account_email_changes():
    now = timezone.now()
    stale = AccountEmailChange.objects.filter(
        Q(expires_at__lte=now) | Q(attempts__gte=5) | Q(session__isnull=True)
        | Q(session__expires_at__lte=now) | Q(session__is_active=False)
        | Q(session__revoked_at__isnull=False)
    )
    ids = list(stale.order_by("expires_at", "pk").values_list("pk", flat=True)[:1000])
    deleted, _ = stale.filter(pk__in=ids).delete()
    return deleted
