"""Shared commercial guard for Custom checkout and its exact pending activation.

Runtime topology, target scope and actual allocation reconciliation are separate
authority. This module cannot authorize payment or publish a grant.
"""

import re
from datetime import timedelta

from django.db.models import Q

from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Project

from .custom_periods import _paid_terms_match, _verified_rows, pending_custom_period
from .go_escrow_balances import outstanding_flex_credits
from .models import CustomWorkspacePeriod, WorkspaceEnterpriseContract, WorkspaceGoAllocation
from .workspace_entitlements import active_paid_subscriptions


def expired_self_service_contract(workspace_id, now):
    """Only identify a genuinely expired, exact historical self-service contract.

    Returning a row is not a settlement/seal receipt. Activation must also
    reconcile the exact prior source/target allocation and re-lock this
    contract before superseding it.
    """
    contract = WorkspaceEnterpriseContract.objects.filter(
        workspace_id=workspace_id,
        status=WorkspaceEnterpriseContract.Status.APPROVED,
        valid_until__lte=now,
    ).first()
    if contract is None:
        return None
    period = (
        _verified_rows(workspace_id)
        .filter(
            contract=contract,
            starts_at__isnull=False,
            ends_at__lte=now,
            activation_review_at__isnull=True,
        )
        .first()
    )
    if (
        period is None
        or not _paid_terms_match(period)
        or period.ends_at != period.starts_at + timedelta(days=30)
        or not period.verified_at <= period.starts_at <= period.activation_deadline
        or not re.fullmatch(r"[a-f0-9]{64}", period.activation_digest)
        or contract.reference != f"self-service-custom:{period.quote_id}"
        or contract.approved_at != period.starts_at
        or contract.valid_from != period.starts_at
        or contract.valid_until != period.ends_at
    ):
        return None
    return contract


def custom_commercial_eligible(project, now, *, pending_period_id=None):
    """Protect existing paid terms, allowing only the exact pending activation."""
    workspace_id = project.account_id
    subscription = getattr(project, "subscription", None)
    providers = (ProjectSubscription.Provider.DIRECT, ProjectSubscription.Provider.MANUAL)
    if (
        not project.is_active
        or not project.account.is_active
        or project.environment != Project.Environment.PRODUCTION
        or subscription is None
        or subscription.provider not in providers
    ):
        return False

    from .event_plan_authority import event_plan_legacy_purchase_allowed

    if not event_plan_legacy_purchase_allowed(workspace_id):
        return False

    periods = CustomWorkspacePeriod.objects.filter(
        workspace_id=workspace_id,
        revoked_at__isnull=True,
    ).filter(Q(starts_at__isnull=True) | Q(ends_at__isnull=True) | Q(ends_at__gt=now))
    if pending_period_id is not None:
        exact = pending_custom_period(workspace_id)
        if exact is None or exact.pk != pending_period_id or exact.quote.project_id != project.pk:
            return False
        if exact.activation_review_at is not None or exact.activation_deadline <= now:
            return False
        periods = periods.exclude(pk=exact.pk)
    if periods.exists():
        return False

    subscriptions = ProjectSubscription.objects.filter(
        project__account_id=workspace_id,
        project__environment=Project.Environment.PRODUCTION,
    )
    if (
        active_paid_subscriptions(workspace_id, now=now).filter(plan_code="team").exists()
        # Cancelling renewal does not erase a previously funded period.
        or subscriptions.filter(plan_code="team", current_period_end__gt=now).exists()
        or subscriptions.exclude(provider__in=providers)
        .exclude(
            status=ProjectSubscription.Status.INACTIVE,
        )
        .exists()
        or subscriptions.exclude(plan_code__in=["free", "flex", "team", "custom"])
        .exclude(
            status=ProjectSubscription.Status.INACTIVE,
        )
        .exists()
        or subscriptions.filter(plan_code="custom")
        .filter(
            Q(current_period_end__gt=now)
            | Q(
                current_period_end__isnull=True,
                status=ProjectSubscription.Status.ACTIVE,
            )
        )
        .exists()
        or WorkspaceGoAllocation.objects.filter(
            workspace_id=workspace_id,
            consumed__isnull=True,
        )
        .exclude(source=WorkspaceGoAllocation.Source.FREE)
        .exists()
    ):
        return False

    for row in subscriptions.filter(plan_code="flex"):
        metadata = row.metadata or {}
        if not isinstance(metadata, dict):
            return False
        remaining = metadata.get("flex_credits", 0)
        # Malformed old balance cannot become an eligible zero.
        if type(remaining) is not int or remaining < 0:
            return False
        if remaining or outstanding_flex_credits(row.pk):
            return False

    if not WorkspaceEnterpriseContract.objects.filter(
        workspace_id=workspace_id,
        status=WorkspaceEnterpriseContract.Status.APPROVED,
    ).exists():
        return True
    return expired_self_service_contract(workspace_id, now) is not None
