"""Meter prepaid Team periods independently of calendar-month reporting."""
from datetime import datetime, timedelta

from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.webhooks.models import Project, UsageMonthly

from .go_escrow_balances import team_escrow

TEAM_DURATION = timedelta(days=30)


def calendar_transition(subscription):
    value = (subscription.metadata or {}).get("team_calendar_from")
    return datetime.fromisoformat(value) if value else None


def period_bounds(subscription, now):
    """Find the active 30-day window even when several renewals were prepaid."""
    end = subscription.current_period_end
    if not (subscription.metadata or {}).get("team_period_start") or end is None or end <= now:
        return None
    transition = calendar_transition(subscription)
    if transition is not None:
        end = min(end, transition)
        if end <= now:
            return None
    windows = (end - now - timedelta(microseconds=1)) // TEAM_DURATION
    current_end = end - windows * TEAM_DURATION
    return current_end - TEAM_DURATION, current_end


def period_used(subscription, start):
    metadata = subscription.metadata or {}
    marker = metadata.get("team_period_start")
    if marker == start.isoformat():
        return max(0, int(metadata.get("team_period_used", 0)))
    if marker:
        return 0
    # Existing passes predate period accounting. Count all monthly-plan units
    # in overlapping months conservatively rather than grant a second allowance.
    return UsageMonthly.objects.filter(
        project__account_id=subscription.project.account_id,
        project__environment=Project.Environment.PRODUCTION,
        period_start__gte=start.date().replace(day=1),
        period_start__lte=timezone.localdate().replace(day=1),
    ).aggregate(used=Sum(Coalesce("monthly_plan_events", "events_ingested"), default=0))["used"]


def period_balances(entitlement, now):
    result = []
    for subscription in entitlement.team:
        bounds = period_bounds(subscription, now)
        if bounds is not None:
            start, end = bounds
            limit = subscription.project.monthly_event_quota
            used = period_used(subscription, start)
            escrow = team_escrow(subscription.pk, start)
            result.append((subscription, start, end, limit, used, escrow))
    return sorted(result, key=lambda row: (row[2], row[0].pk))


def charge_team_periods(balances, quantity):
    """Caller holds the workspace lock; rollback with the intake transaction."""
    remaining = quantity
    for subscription, start, _, limit, used, escrow in balances:
        available = remaining if limit is None else limit - used - escrow["spent"] - escrow["held"]
        charge = min(remaining, max(0, available))
        if charge:
            subscription.metadata = {
                **subscription.metadata,
                "team_period_start": start.isoformat(),
                "team_period_used": used + charge,
            }
            subscription.save(update_fields=["metadata", "updated_at"])
            remaining -= charge
        if not remaining:
            break
    return quantity - remaining
