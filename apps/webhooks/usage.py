from django.conf import settings
from django.db import connection, models, transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, PermissionDenied

from .models import Account, Project, UsageMonthly


class EventQuotaExceeded(APIException):
    status_code = 429
    default_code = "EVENT_QUOTA_EXCEEDED"

    def __init__(self, quota: int):
        super().__init__(
            {
                "detail": "The project has reached its monthly event quota.",
                "code": self.default_code,
                "quota": quota,
            }
        )


class EventCreditsExhausted(APIException):
    status_code = 402
    default_code = "EVENT_CREDITS_EXHAUSTED"
    default_detail = (
        "Your Flex event credits are exhausted. Add more credits in billing."
    )


def current_period_start():
    return timezone.localdate().replace(day=1)


def _get_or_create_usage(project_id) -> UsageMonthly:
    usage, _ = UsageMonthly.objects.get_or_create(
        project_id=project_id,
        period_start=current_period_start(),
    )
    return usage


@transaction.atomic
def consume_event_quota(project: Project) -> UsageMonthly:
    # Acquire locks in subscription -> usage order. The same order is
    # used by Paystack settlement to avoid double-spend of Flex credits.
    from apps.controlplane.models import ProjectSubscription

    # Share the active-account lock across writers but serialize with deactivation.
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT is_active FROM webhooks_account WHERE id = %s FOR SHARE",
                [project.account_id],
            )
            row = cursor.fetchone()
            active = row and row[0]
    else:
        active = Account.objects.select_for_update().filter(
            pk=project.account_id, is_active=True
        ).exists()
    if not active:
        raise PermissionDenied({"detail": "Workspace is inactive.", "code": "WORKSPACE_INACTIVE"})

    subscription = (
        ProjectSubscription.objects.select_for_update()
        .filter(project_id=project.pk)
        .first()
    )
    is_direct = bool(
        subscription and subscription.provider == ProjectSubscription.Provider.DIRECT
    )
    is_flex = bool(is_direct and subscription.plan_code == "flex")
    if is_flex:
        # A suspended/cancelled Flex subscription is never an unlimited plan.
        if subscription.status != ProjectSubscription.Status.ACTIVE:
            raise EventCreditsExhausted()
        metadata = dict(subscription.metadata or {})
        credits = int(metadata.get("flex_credits", 0))
        if credits <= 0:
            raise EventCreditsExhausted()
    usage, _ = UsageMonthly.objects.select_for_update().get_or_create(
        project_id=project.id,
        period_start=current_period_start(),
    )

    quota = None if is_flex else project.monthly_event_quota
    if (
        is_direct
        and subscription.plan_code != "flex"
        and (
            subscription.status != ProjectSubscription.Status.ACTIVE
            or (
                subscription.current_period_end
                and subscription.current_period_end <= timezone.now()
            )
        )
    ):
        quota = settings.CONTROL_DEFAULT_EVENT_QUOTA
    if quota is not None and usage.events_ingested >= quota:
        raise EventQuotaExceeded(quota)
    if is_flex:
        metadata["flex_credits"] = credits - 1
        subscription.metadata = metadata
        subscription.save(update_fields=["metadata", "updated_at"])
    usage.events_ingested += 1
    usage.save(update_fields=["events_ingested", "updated_at"])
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
