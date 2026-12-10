"""One calendar-month Free pool per workspace owner, not per sign-in or API key."""

from django.conf import settings
from django.db.models import Sum
from django.db.models.functions import Coalesce

from apps.billing.workspace_entitlements import effective_resource_plan
from apps.controlplane.models import AccountMembership

from .models import FreeOwnerMonthlyUsage, UsageMonthly


def allowance_owner(workspace_id):
    # The oldest active owner is canonical if a legacy workspace has co-owners.
    return (
        AccountMembership.objects.filter(
            account_id=workspace_id, role=AccountMembership.Role.OWNER,
            is_active=True, user__is_active=True,
        )
        .order_by("created_at", "pk")
        .values_list("user_id", flat=True)
        .first()
    )


def _existing_usage(owner, period):
    # Seed only once. Include usage on inactive workspaces and projects so
    # closing them doesn't return allowance before the first new admission.
    in_month = UsageMonthly.objects.filter(
        period_start=period,
        project__account__memberships__user_id=owner,
        project__account__memberships__role=AccountMembership.Role.OWNER,
        project__account__memberships__is_active=True,
    )
    workspace_ids = in_month.order_by().values_list("project__account_id", flat=True).distinct()
    free_workspaces = [
        workspace_id for workspace_id in workspace_ids
        if allowance_owner(workspace_id) == owner
        and effective_resource_plan(workspace_id) == "free"
    ]
    return in_month.filter(project__account_id__in=free_workspaces).aggregate(
        used=Sum(Coalesce("monthly_plan_events", "events_ingested"), default=0),
    )["used"]


def lock_free_pool(owner, period):
    # Create the owner/month row before reading the seed. Concurrent sends
    # from sibling workspaces serialize before either can admit new events.
    row, created = FreeOwnerMonthlyUsage.objects.select_for_update().get_or_create(
        owner_id=owner, period_start=period,
    )
    if created:
        row.used = _existing_usage(owner, period)
    return row


def free_pool_remaining(workspace_id, period):
    owner = allowance_owner(workspace_id)
    if owner is None:
        return None
    used = FreeOwnerMonthlyUsage.objects.filter(
        owner_id=owner, period_start=period,
    ).values_list("used", flat=True).first()
    if used is None:
        used = _existing_usage(owner, period)
    return max(0, settings.CONTROL_DEFAULT_EVENT_QUOTA - used)
