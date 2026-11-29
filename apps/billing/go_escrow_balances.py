"""Read allocation balances while holding the workspace lock for mutations."""

from django.db.models import Q, Sum

from .models import WorkspaceGoAllocation


def outstanding_flex_credits(subscription_id):
    return WorkspaceGoAllocation.objects.filter(
        subscription_id=subscription_id, source=WorkspaceGoAllocation.Source.FLEX,
        consumed__isnull=True,
    ).aggregate(units=Sum("units", default=0))["units"]


def team_escrow(subscription_id, start):
    return WorkspaceGoAllocation.objects.filter(
        subscription_id=subscription_id, source=WorkspaceGoAllocation.Source.TEAM,
        period_start=start,
    ).aggregate(
        held=Sum("units", filter=Q(consumed__isnull=True), default=0),
        spent=Sum("consumed", default=0),
    )


def escrow_requires_refund_review(workspace_id, purchase_at):
    return WorkspaceGoAllocation.objects.filter(workspace_id=workspace_id).filter(
        Q(consumed__isnull=True) | Q(consumed__gt=0, expires_at__gt=purchase_at)
    ).exists()


def request_refund_seal(workspace_id, purchase_at, now):
    """Queue a fence in the provider refund transaction under the workspace lock."""
    WorkspaceGoAllocation.objects.filter(
        workspace_id=workspace_id,
        expires_at__gt=purchase_at,
        consumed__isnull=True,
        refund_seal_requested_at__isnull=True,
    ).update(refund_seal_requested_at=now)
