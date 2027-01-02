"""Read-only plan and balance facts shared by the dashboard and Support."""

from django.db.models import Max, Q, Sum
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


def usage_snapshot(project, *, current=None, observation=None, observation_complete=None,
                   observation_basis=None, observation_period=None):
    require_production_accounting(project)
    period = current_period_start()
    if observation_period is not None and period != observation_period:
        observation = None
        observation_complete = False
        observation_basis = None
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
            **({"workspace_allowance_observation_version": 1,
                "workspace_allowance_live": False,
                "workspace_flex_credits_remaining": None,
                "workspace_allowance_observation_basis": observation_basis}
               if observation_period is not None else {}),
            "workspace_monthly_events": used,
            "allowance_type": "monthly",
            "event_quota": quota,
            "events_remaining": None if quota is None else max(0, quota - used),
            "allowance_window": "calendar_month",
            "team_periods": [],
            "flex_credits_remaining": None,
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
    observed_allocation = None
    live_delta = 0
    if observation is not None:
        observed_allocation = WorkspaceGoAllocation.objects.filter(
            pk=observation.allocation_id, workspace_id=project.account_id, month=period,
            consumed__isnull=True, refund_seal_requested_at__isnull=True,
            expires_at__gt=now,
        ).first()
        if (observed_allocation is None
                or not (observed_allocation.observed_consumed or 0)
                    <= observation.consumed <= observed_allocation.units):
            observation = observed_allocation = None
            observation_complete = False
        else:
            live_delta = observation.consumed - (observed_allocation.observed_consumed or 0)
    flex_display_balance = credits
    if observation_period is not None and entitlement.flex:
        for allocation in WorkspaceGoAllocation.objects.filter(
            workspace_id=project.account_id,
            subscription_id__in=[item.pk for item in entitlement.flex],
            source=WorkspaceGoAllocation.Source.FLEX, consumed__isnull=True,
            refund_seal_requested_at__isnull=True, expires_at__gt=now,
        ).only("units", "observed_consumed", "target_id"):
            observed_units = (observation.consumed if observation is not None
                              and allocation.pk == observation.allocation_id
                              else allocation.observed_consumed)
            if allocation.target_id is None or observed_units is None:
                flex_display_balance = None
                break
            flex_display_balance += allocation.units - observed_units
    balances = period_balances(entitlement, now)
    monthly_team = [row for row in entitlement.team if period_bounds(row, now) is None]
    if entitlement.plan == "free":
        monthly_used += free_calendar_escrow(project.account_id, period, held=False)
    calendar_display_used = monthly_used
    if (entitlement.plan == "free" and observed_allocation is not None
            and observed_allocation.source == WorkspaceGoAllocation.Source.FREE):
        calendar_display_used += live_delta
    if observation_period is not None and monthly_team:
        ids = [row.pk for row in monthly_team]
        # Source's persisted observations already include exactly these committed
        # units; live_delta below is only the unobserved difference.
        grants = WorkspaceGoAllocation.objects.filter(
            workspace_id=project.account_id, subscription_id__in=ids,
            source=WorkspaceGoAllocation.Source.TEAM, month=period,
        )
        calendar_display_used += sum(
            grant.consumed if grant.consumed is not None else grant.observed_consumed or 0
            for grant in grants.only("consumed", "observed_consumed")
        )
        if (observed_allocation is not None
                and observed_allocation.source == WorkspaceGoAllocation.Source.TEAM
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
        **({"workspace_allowance_observation_version": 1,
            "workspace_allowance_live": observation_complete,
            "workspace_allowance_observation_basis": observation_basis,
            "workspace_allowance_calendar_used": calendar_display_used,
            "workspace_flex_credits_remaining": (
                flex_display_balance if credits_only or entitlement.flex else None),
            } if observation_period is not None else {}),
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
                 and observed_allocation.source == WorkspaceGoAllocation.Source.TEAM
                 and observed_allocation.subscription_id == plan_subscription.pk
                 and observed_allocation.period_start == start else 0),
             "remaining": None if cap is None else max(
                 0, cap - used - escrow["spent"] - escrow["held"],
             )}
            for plan_subscription, start, end, cap, used, escrow in balances
        ],
        "flex_credits_remaining": credits if credits_only or entitlement.flex else None,
        "effective_plan": "flex" if entitlement.flex_suspended else entitlement.plan,
        "plan_status": "active" if entitlement.has_paid_plan else (
            subscription.status if subscription else "unconfigured"
        ),
    }
