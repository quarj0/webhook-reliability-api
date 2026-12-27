from django.db import models, transaction
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.billing.go_escrow_balances import (
    calendar_team_escrow,
    free_calendar_escrow,
    outstanding_flex_credits,
)
from apps.billing.team_periods import charge_team_periods, period_balances, period_bounds
from apps.billing.workspace_entitlements import flex_credits, lock_workspace, workspace_entitlement
from apps.controlplane.models import ProjectSubscription
from apps.events.delivery_plane import require_django_delivery
from apps.events.django_admission import require_unfrozen_django_admission
from apps.projects.environments import require_production_accounting

from .models import Project, UsageMonthly


class EventQuotaExceeded(APIException):
    status_code = 429
    default_code = "EVENT_QUOTA_EXCEEDED"

    def __init__(self, quota: int):
        super().__init__(
            {
                "detail": "The workspace has reached its event allowance.",
                "code": self.default_code,
                "quota": quota,
            }
        )


class CustomMeterUnavailable(APIException):
    status_code = 503
    default_code = "CUSTOM_METER_UNAVAILABLE"
    default_detail = "The workspace Custom metering authority is temporarily unavailable."


class EventPlanMeterUnavailable(APIException):
    status_code = 503
    default_code = "EVENT_PLAN_METER_UNAVAILABLE"
    default_detail = "The workspace versioned credit authority is temporarily unavailable."


class EventCreditsExhausted(APIException):
    status_code = 402
    default_code = "EVENT_CREDITS_EXHAUSTED"
    default_detail = "Your Flex event credits are exhausted. Add more credits in billing."


def current_period_start():
    return timezone.localdate().replace(day=1)


def _get_or_create_usage(project_id) -> UsageMonthly:
    usage, _ = UsageMonthly.objects.get_or_create(
        project_id=project_id,
        period_start=current_period_start(),
    )
    return usage


def workspace_monthly_used(account_id, period_start):
    return UsageMonthly.objects.filter(
        project__account_id=account_id, period_start=period_start,
        project__environment=Project.Environment.PRODUCTION,
    ).aggregate(
        used=models.Sum(Coalesce("monthly_plan_events", "events_ingested"), default=0),
    )["used"]


@transaction.atomic
def consume_event_quota(project: Project, *, quantity=1) -> UsageMonthly:
    require_production_accounting(project)
    require_django_delivery(project.pk)
    lock_workspace(project.account_id, require_active=True)
    require_unfrozen_django_admission(project.pk)
    from apps.billing.custom_runtime import legacy_intake_allowed
    from apps.billing.event_plan_runtime import (
        legacy_intake_allowed as event_plan_legacy_intake_allowed,
    )

    if not legacy_intake_allowed(project.account_id):
        raise CustomMeterUnavailable()
    if not event_plan_legacy_intake_allowed(project.account_id):
        raise EventPlanMeterUnavailable()
    external = ProjectSubscription.objects.select_for_update().filter(
        project_id=project.pk,
        provider__in=(ProjectSubscription.Provider.RAPIDAPI, ProjectSubscription.Provider.JOJAPI),
    ).first()
    if external is not None:
        # Provider-managed projects retain their own production quota, including
        # unlimited plans. Never substitute the direct Free workspace allowance.
        quota = Project.objects.values_list("monthly_event_quota", flat=True).get(pk=project.pk)
        usage, _ = UsageMonthly.objects.select_for_update().get_or_create(
            project_id=project.pk, period_start=current_period_start(),
        )
        if quota is not None and usage.events_ingested + quantity > quota:
            raise EventQuotaExceeded(quota)
        previous = usage.monthly_plan_events
        usage.monthly_plan_events = (
            usage.events_ingested if previous is None else previous
        ) + quantity
        usage.events_ingested += quantity
        usage.save(update_fields=["monthly_plan_events", "events_ingested", "updated_at"])
        return usage
    entitlement = workspace_entitlement(project)
    if entitlement.flex_suspended:
        raise EventCreditsExhausted()
    period = current_period_start()
    usage, _ = UsageMonthly.objects.select_for_update().get_or_create(
        project_id=project.pk, period_start=period,
    )

    monthly_charge = 0
    now = timezone.now()
    balances = period_balances(entitlement, now)
    team_charge = charge_team_periods(balances, quantity)
    remainder = quantity - team_charge
    # Unmarked historical Team passes retain their existing calendar-month contract.
    monthly_team = [row for row in entitlement.team if period_bounds(row, now) is None]
    monthly_limits = [row.project.monthly_event_quota for row in monthly_team]
    if entitlement.plan == "free":
        monthly_limits = [entitlement.monthly_limit]
    if monthly_limits:
        if any(limit is None for limit in monthly_limits):
            monthly_charge = remainder
        else:
            used = workspace_monthly_used(project.account_id, period)
            if entitlement.plan == "free":
                used += free_calendar_escrow(project.account_id, period)
            if monthly_team:
                used += calendar_team_escrow([row.pk for row in monthly_team], period)
            monthly_charge = min(remainder, max(sum(monthly_limits) - used, 0))

    debit = remainder - monthly_charge
    if debit and not entitlement.flex:
        raise EventQuotaExceeded(entitlement.monthly_limit)
    for subscription in entitlement.flex:
        if not debit:
            break
        credits = flex_credits(subscription)
        charge = min(debit, max(0, credits - outstanding_flex_credits(subscription.pk)))
        if charge:
            subscription.metadata = {**subscription.metadata, "flex_credits": credits - charge}
            subscription.save(update_fields=["metadata", "updated_at"])
            debit -= charge
    if debit:
        raise EventCreditsExhausted()

    previous_monthly = usage.monthly_plan_events
    if previous_monthly is None:
        previous_monthly = usage.events_ingested
    usage.monthly_plan_events = previous_monthly + monthly_charge
    usage.events_ingested += quantity
    usage.save(update_fields=["monthly_plan_events", "events_ingested", "updated_at"])
    return usage


def record_delivery_attempt(project_id) -> None:
    usage = _get_or_create_usage(project_id)
    UsageMonthly.objects.filter(pk=usage.pk).update(
        delivery_attempts=models.F("delivery_attempts") + 1
    )


def record_terminal_event(project_id, *, delivered: bool) -> None:
    usage = _get_or_create_usage(project_id)
    field = "events_delivered" if delivered else "events_failed"
    UsageMonthly.objects.filter(pk=usage.pk).update(**{field: models.F(field) + 1})


def get_current_usage(project: Project) -> UsageMonthly:
    return _get_or_create_usage(project.id)
