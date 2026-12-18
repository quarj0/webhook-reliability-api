"""Included notification admission, shared by all existing email producers."""

from datetime import UTC

from django.conf import settings
from django.db.models import Q, Sum
from django.utils import timezone

from apps.webhooks.models import Project

from .entitlements import FREE_HOURLY_LIMIT, paid_alert_plan
from .models import FailureAlertRateWindow, ProjectAlertPolicy, WorkspaceAlertAdmissionLock

DEFAULT_PER_PROJECT_HOUR = 1
MAX_PER_PROJECT_HOUR = 5


def included_limit(project_id, *, paid=None):
    if paid is None:
        account_id = Project.objects.values_list("account_id", flat=True).get(pk=project_id)
        paid = paid_alert_plan(account_id)
    if not paid:
        return FREE_HOURLY_LIMIT
    return ProjectAlertPolicy.objects.filter(project_id=project_id).values_list(
        "included_per_hour", flat=True,
    ).first() or DEFAULT_PER_PROJECT_HOUR


def locked_policy(project_id):
    # Caller must hold an atomic transaction. Always lock policy before window.
    policy, _ = ProjectAlertPolicy.objects.select_for_update().get_or_create(
        project_id=project_id,
    )
    return policy


def workspace_limits(*, paid):
    # Deployment files no longer inject workspace alert limits. Internal fixtures
    # can still exercise explicit ceilings without changing the deployed policy.
    hourly = getattr(settings, "HOOKSTRIDE_WORKSPACE_ALERTS_PER_HOUR", None)
    if paid:
        # Included paid alerts do not have a workspace calendar-month cutoff.
        return hourly, None
    hourly = min(hourly, FREE_HOURLY_LIMIT) if hourly is not None else FREE_HOURLY_LIMIT
    return hourly, getattr(settings, "HOOKSTRIDE_WORKSPACE_ALERTS_PER_MONTH", None)


def _hour_start():
    return timezone.now().astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def _workspace_counts(account_id, hour_start):
    month_start = hour_start.replace(day=1, hour=0)
    return FailureAlertRateWindow.objects.filter(
        project__account_id=account_id,
        window_start__gte=month_start,
        window_start__lte=hour_start,
    ).aggregate(
        hour=Sum("reserved_count", filter=Q(window_start=hour_start), default=0),
        month=Sum("reserved_count", default=0),
    )


def workspace_budget_snapshot(account_id):
    hour_limit, month_limit = workspace_limits(paid=paid_alert_plan(account_id))
    if hour_limit is None and month_limit is None:
        return None
    hour_start = _hour_start()
    counts = _workspace_counts(account_id, hour_start)
    return {
        "hour_limit": hour_limit, "hour_reserved": counts["hour"],
        "month_limit": month_limit, "month_reserved": counts["month"],
        "hour_start": hour_start.isoformat(),
        "month_start": hour_start.replace(day=1, hour=0).isoformat(),
    }


def locked_window(project_id):
    # All producers take the dedicated workspace admission lock before the
    # project policy and window. No provider I/O occurs inside the transaction.
    account_id = Project.objects.values_list("account_id", flat=True).get(pk=project_id)
    WorkspaceAlertAdmissionLock.objects.select_for_update().get_or_create(account_id=account_id)
    paid = paid_alert_plan(account_id)
    hour_limit, month_limit = workspace_limits(paid=paid)
    policy = locked_policy(project_id)
    window_start = _hour_start()
    counter, _ = FailureAlertRateWindow.objects.select_for_update().get_or_create(
        project_id=project_id, window_start=window_start,
    )
    limit = policy.included_per_hour if paid else FREE_HOURLY_LIMIT
    if hour_limit is not None or month_limit is not None:
        counts = _workspace_counts(account_id, window_start)
        # Existing callers compare reserved_count to this effective threshold
        # and increment the same locked counter after durable outbox creation.
        for cap, used in ((hour_limit, counts["hour"]), (month_limit, counts["month"])):
            if cap is not None:
                limit = min(limit, counter.reserved_count + max(0, cap - used))
    return counter, limit
