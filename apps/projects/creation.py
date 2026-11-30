"""Production-compatible project admission, separate from event metering."""

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Account, Project


def can_add_project(account_id):
    if not Project.objects.filter(account_id=account_id, is_active=True).exists():
        return True
    paid = ProjectSubscription.objects.filter(
        project__account_id=account_id,
        project__is_active=True,
        provider__in=[ProjectSubscription.Provider.DIRECT, ProjectSubscription.Provider.MANUAL],
        status=ProjectSubscription.Status.ACTIVE,
        plan_code__in=["team", "flex"],
    ).filter(
        Q(plan_code="flex") | Q(current_period_end__isnull=True)
        | Q(current_period_end__gt=timezone.now())
    )
    for subscription in paid:
        if subscription.plan_code == "team":
            return True
        try:
            if int((subscription.metadata or {}).get("flex_credits", 0)) > 0:
                return True
        except (TypeError, ValueError):
            continue
    return False


@transaction.atomic
def provision_project(*, account_id, name, slug):
    Account.objects.select_for_update(no_key=True).only("pk").get(pk=account_id)
    if not can_add_project(account_id):
        raise PermissionDenied({
            "detail": "Free workspaces can have one active project. Upgrade to add more.",
            "code": "FREE_PROJECT_LIMIT",
        })
    # Preserve production's per-project allowance until workspace metering is promoted.
    project = Project.objects.create(
        account_id=account_id, name=name, slug=slug,
        monthly_event_quota=settings.CONTROL_DEFAULT_EVENT_QUOTA,
    )
    ProjectSubscription.objects.create(
        project=project, provider=ProjectSubscription.Provider.DIRECT,
        plan_code="free", status=ProjectSubscription.Status.ACTIVE,
    )
    return project
