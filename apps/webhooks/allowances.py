"""Read-only plan and balance facts shared by the dashboard and Support."""

from hashlib import sha256

from django.db.models import F, Max, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.billing.go_escrow_balances import (
    calendar_team_escrow,
    free_calendar_escrow,
    outstanding_flex_credits,
)
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.team_periods import period_balances, period_bounds
from apps.billing.workspace_entitlements import flex_credits, workspace_entitlement
from apps.controlplane.models import ProjectSubscription
from apps.projects.environments import require_production_accounting

from .models import Project, UsageMonthly
from .usage import current_period_start, workspace_monthly_used


def usage_snapshot(
    project, *, current=None, observation=None, observation_complete=None, observation_basis=None,
    observation_period=None,
):
    require_production_accounting(project)
    # New authority uses distinct purchased-unit policies. Legacy source
    # counters can never describe this workspace's current paid allowance.
    from apps.billing.versioned_balance_api import (
        dashboard_allowance_envelope,
        dashboard_balance_snapshot,
    )

    snapshot = dashboard_balance_snapshot(project.account_id)
    if snapshot is not None:
        return dashboard_allowance_envelope(snapshot)
    result = _legacy_usage_snapshot(
        project, current=current, observation=observation,
        observation_complete=observation_complete, observation_basis=observation_basis,
        observation_period=observation_period,
    )
    # Activation may commit in a caller's non-repeatable-read transaction.
    snapshot = dashboard_balance_snapshot(project.account_id)
    return result if snapshot is None else dashboard_allowance_envelope(snapshot)


def _legacy_usage_snapshot(
    project, *, current=None, observation=None, observation_complete=None, observation_basis=None,
    observation_period=None,
):
    period = current_period_start()
    if observation_period is not None and period != observation_period:
        # A UTC rollover while the private request was in flight must not
        # attach an old-month counter to the new allowance.
        observation = None
        observation_complete = False
        observation_basis = sha256(f"rollover:{period}:{observation_basis}".encode()).hexdigest()
    usage = current or UsageMonthly.objects.filter(project=project, period_start=period).first()
    external = ProjectSubscription.objects.filter(
        project_id=project.pk,
        provider__in=(ProjectSubscription.Provider.RAPIDAPI, ProjectSubscription.Provider.JOJAPI),
    ).select_related("project").first()
    if external is not None:
        quota = external.project.monthly_event_quota
        used = usage.events_ingested if usage else 0
        reconciled = usage.go_events_ingested if usage else 0
        return {
            "period_start": period.isoformat(),
            "events_accepted": used + reconciled,
            "workspace_events_accepted": used + reconciled,
            "workspace_go_events_reconciled": reconciled,
            "workspace_go_events_reserved": 0,
            "workspace_go_usage_observed_at": None,
            "workspace_allowance_observation_version": 1,
            "workspace_allowance_live": observation_complete,
            "workspace_allowance_observation_basis": observation_basis,
            "workspace_monthly_events": used,
            "allowance_type": "monthly",
            "event_quota": quota,
            "events_remaining": None if quota is None else max(0, quota - used),
            "allowance_window": "calendar_month",
            "team_periods": [],
            "flex_credits_remaining": None,
            "workspace_flex_credits_remaining": None,
            "effective_plan": external.plan_code,
            "plan_status": external.status,
        }
    entitlement = workspace_entitlement(project)
    credits = sum(
        max(0, flex_credits(item) - outstanding_flex_credits(item.pk))
        for item in entitlement.flex
    )
    credits_only = entitlement.plan == "flex" or entitlement.flex_suspended
    limit = entitlement.monthly_limit
    monthly_used = workspace_monthly_used(project.account_id, period)
    now = timezone.now()
    # Public reserve semantics remain unchanged. For display only, include
    # committed unspent delivery capacity held by the Go workspace, rather than
    # showing only the source credits available for another reservation.
    live_delta = 0
    observed_allocation = None
    if observation is not None:
        observed_allocation = WorkspaceGoAllocation.objects.filter(
            pk=observation.allocation_id, workspace_id=project.account_id, month=period,
            consumed__isnull=True,
        ).first()
        if (observed_allocation is None or observed_allocation.expires_at <= now or not
                max(observed_allocation.free_consumed, observed_allocation.observed_consumed or 0)
                <= observation.consumed <= observed_allocation.units):
            observation_complete = False
            observation = None
            observed_allocation = None
            observation_basis = sha256(
                f"allocation-unavailable:{observation_basis}".encode()
            ).hexdigest()
        else:
            live_delta = observation.consumed - (observed_allocation.observed_consumed or 0)
    flex_display_balance = credits
    if entitlement.flex:
        open_flex = WorkspaceGoAllocation.objects.filter(
            workspace_id=project.account_id,
            subscription_id__in=[item.pk for item in entitlement.flex],
            source=WorkspaceGoAllocation.Source.FLEX,
            consumed__isnull=True, refund_seal_requested_at__isnull=True,
            expires_at__gt=now,
        )
        for allocation in open_flex.only("units", "observed_consumed", "target_id"):
            observed_units = (
                observation.consumed if observation is not None
                and allocation.pk == observation.allocation_id
                else allocation.observed_consumed
            )
            if allocation.target_id is None or observed_units is None:
                flex_display_balance = None
                break
            flex_display_balance += allocation.units - observed_units
    balances = period_balances(entitlement, now)
    monthly_team = [row for row in entitlement.team if period_bounds(row, now) is None]
    if entitlement.plan == "free":
        monthly_used += free_calendar_escrow(project.account_id, period, held=False)
    # Keep source availability calculations untouched. Display calendar usage
    # includes committed target spend, not the source's entire held capacity.
    calendar_display_used = monthly_used
    if (entitlement.plan == "free" and observed_allocation is not None
            and observed_allocation.source == "free"):
        calendar_display_used += live_delta
    if monthly_team:
        ids = [row.pk for row in monthly_team]
        calendar_display_used += WorkspaceGoAllocation.objects.filter(
            workspace_id=project.account_id, subscription_id__in=ids,
            source=WorkspaceGoAllocation.Source.TEAM, month=period,
        ).aggregate(spent=Sum(
            Coalesce("consumed", "observed_consumed") - F("free_consumed"), default=0,
        ))["spent"]
        if (observed_allocation is not None and observed_allocation.source == "team"
                and observed_allocation.subscription_id in ids):
            calendar_display_used += live_delta
    monthly_available_used = monthly_used
    if monthly_team:
        monthly_available_used += calendar_team_escrow([row.pk for row in monthly_team], period)
    remaining = None if credits_only or limit is None else max(0, limit - monthly_available_used)
    if balances:
        undated = [row.project.monthly_event_quota for row in monthly_team]
        if limit is not None:
            remaining = sum(
                max(0, cap - used - escrow["spent"] - escrow["held"])
                for _, _, _, cap, used, escrow in balances
            )
            if undated:
                remaining += max(0, sum(undated) - monthly_available_used)
    go_usage = WorkspaceGoAllocation.objects.filter(
        workspace_id=project.account_id, month=period,
    ).aggregate(
        reserved=Sum("units", filter=Q(consumed__isnull=True), default=0),
        observed_at=Max("usage_observed_at"),
    )
    observed_at = observation.observed_at if observation is not None else go_usage["observed_at"]
    workspace_usage = UsageMonthly.objects.filter(
        project__account_id=project.account_id, period_start=period,
        project__environment=Project.Environment.PRODUCTION,
    ).aggregate(django=Sum("events_ingested", default=0), go=Sum("go_events_ingested", default=0))
    subscription = getattr(project, "subscription", None)
    return {
        "period_start": period.isoformat(),
        "events_accepted": usage.events_ingested + usage.go_events_ingested if usage else 0,
        "workspace_events_accepted": workspace_usage["django"] + workspace_usage["go"],
        "workspace_go_events_reconciled": workspace_usage["go"],
        "workspace_go_events_reserved": go_usage["reserved"],
        "workspace_go_usage_observed_at": observed_at.isoformat() if observed_at else None,
        "workspace_allowance_observation_version": 1,
        "workspace_allowance_live": observation_complete,
        "workspace_allowance_observation_basis": observation_basis,
        "workspace_allowance_calendar_used": calendar_display_used,
        "workspace_monthly_events": monthly_used,
        "allowance_type": "credits" if credits_only else "monthly",
        "event_quota": None if credits_only else limit,
        "events_remaining": remaining,
        "allowance_window": (
            "prepaid_period" if balances else "credits" if credits_only else "calendar_month"
        ),
        "team_periods": [
            {"start": start.isoformat(), "end": end.isoformat(), "limit": cap,
             "used": used + escrow["spent"] + (
                 live_delta if observed_allocation is not None
                 and observed_allocation.source == "team"
                 and observed_allocation.subscription_id == subscription.pk
                 and observed_allocation.period_start == start else 0
             ),
             "remaining": None if cap is None else max(
                 0, cap - used - escrow["spent"] - escrow["held"],
             )}
            for subscription, start, end, cap, used, escrow in balances
        ],
        "flex_credits_remaining": credits if credits_only or entitlement.flex else None,
        "workspace_flex_credits_remaining": (
            flex_display_balance if credits_only or entitlement.flex else None
        ),
        "effective_plan": "flex" if entitlement.flex_suspended else entitlement.plan,
        "plan_status": "active" if entitlement.has_paid_plan else (
            subscription.status if subscription else "unconfigured"
        ),
    }
