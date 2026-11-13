"""Read-only allowance facts shared by the Control API, dashboard and Support."""

from django.conf import settings
from django.utils import timezone

from apps.controlplane.models import ProjectSubscription

from .models import UsageMonthly
from .usage import current_period_start


def usage_snapshot(project, *, current=None):
    period = current_period_start()
    row = (
        current
        if current is not None
        else UsageMonthly.objects.filter(project=project, period_start=period).first()
    )
    accepted = row.events_ingested if row else 0
    subscription = ProjectSubscription.objects.filter(project=project).first()
    direct = bool(subscription and subscription.provider == ProjectSubscription.Provider.DIRECT)
    flex = bool(direct and subscription.plan_code == "flex")
    active = bool(subscription and subscription.status == ProjectSubscription.Status.ACTIVE)
    quota = project.monthly_event_quota
    effective_plan = subscription.plan_code if subscription else "free"
    if (
        direct
        and not flex
        and (
            not active
            or (
                subscription.current_period_end
                and subscription.current_period_end <= timezone.now()
            )
        )
    ):
        quota = settings.CONTROL_DEFAULT_EVENT_QUOTA
        effective_plan = "free"
    credits = (
        max(0, int((subscription.metadata or {}).get("flex_credits", 0))) if flex and active else 0
    )
    return {
        "period_start": period.isoformat(),
        "events_accepted": accepted,
        "allowance_type": "credits" if flex else "monthly",
        "event_quota": None if flex else quota,
        "events_remaining": None if flex or quota is None else max(0, quota - accepted),
        "flex_credits_remaining": credits if flex else None,
        "effective_plan": effective_plan,
        "plan_status": subscription.status if subscription else "unconfigured",
    }
