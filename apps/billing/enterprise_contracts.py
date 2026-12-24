"""Canonical Enterprise feature entitlement, independent of deployment readiness."""

from django.utils import timezone

from apps.billing.models import WorkspaceEnterpriseContract
from apps.billing.plan_policy import ENTERPRISE_CONTRACT_FEATURES


def active_enterprise_contract(account_id, *, now=None):
    """Return the actual current approved agreement for an exact active workspace."""
    now = now or timezone.now()
    return WorkspaceEnterpriseContract.objects.filter(
        workspace_id=account_id,
        workspace__is_active=True,
        status=WorkspaceEnterpriseContract.Status.APPROVED,
        approved_at__lte=now,
        valid_from__lte=now,
        valid_until__gt=now,
    ).first()


def contract_for_enterprise_feature(account_id, feature, *, now=None):
    """Resolve an approved agreement only for a feature in the canonical package."""
    if feature not in ENTERPRISE_CONTRACT_FEATURES:
        return None
    return active_enterprise_contract(account_id, now=now)


def enterprise_feature_available(account_id, feature, *, now=None):
    """The canonical Enterprise package is not a per-workspace feature grant."""
    return contract_for_enterprise_feature(account_id, feature, now=now) is not None
