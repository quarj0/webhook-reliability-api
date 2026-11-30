"""Shared workspace allowances backed by the original prepaid purchase records."""

from dataclasses import dataclass

from django.conf import settings
from django.db.models import Min, Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Account, Project


@dataclass(frozen=True)
class WorkspaceEntitlement:
    plan: str
    monthly_limit: int | None
    flex: tuple[ProjectSubscription, ...] = ()
    has_paid_plan: bool = False
    flex_suspended: bool = False
    team: tuple[ProjectSubscription, ...] = ()


def lock_workspace(account_id):
    # Keep FK inserts compatible with this lock. Intake and billing mutations
    # take the workspace lock before individual subscriptions and usage rows.
    Account.objects.select_for_update(no_key=True).only("pk").get(pk=account_id)


def active_paid_subscriptions(account_id, *, now=None):
    now = now or timezone.now()
    return (
        ProjectSubscription.objects.filter(
            project__account_id=account_id,
            provider__in=[ProjectSubscription.Provider.DIRECT, ProjectSubscription.Provider.MANUAL],
            status=ProjectSubscription.Status.ACTIVE,
            plan_code__in=["team", "flex"],
        )
        .filter(
            Q(plan_code="flex") | Q(current_period_end__isnull=True) | Q(current_period_end__gt=now)
        )
        .select_related("project")
        .order_by("pk")
    )


def workspace_entitlement(project, *, subscriptions=None):
    paid = tuple(
        active_paid_subscriptions(project.account_id) if subscriptions is None else subscriptions
    )
    team = tuple(row for row in paid if row.plan_code == "team")
    flex = tuple(row for row in paid if row.plan_code == "flex")
    if team:
        allowances = [row.project.monthly_event_quota for row in team]
        quota = sum(allowances) if all(value is not None for value in allowances) else None
        return WorkspaceEntitlement("team", quota, flex, has_paid_plan=True, team=team)
    if flex:
        return WorkspaceEntitlement("flex", None, flex, has_paid_plan=True)

    if ProjectSubscription.objects.filter(
        project__account_id=project.account_id, plan_code="flex",
        provider=ProjectSubscription.Provider.DIRECT,
    ).exists():
        return WorkspaceEntitlement("free", 0, flex_suspended=True)

    # Historic operator-provisioned projects can carry a custom lower limit.
    limit = Project.objects.filter(
        account_id=project.account_id, is_active=True,
    ).aggregate(limit=Min("monthly_event_quota"))["limit"]
    if limit is None or limit > settings.CONTROL_DEFAULT_EVENT_QUOTA:
        limit = settings.CONTROL_DEFAULT_EVENT_QUOTA
    return WorkspaceEntitlement("free", limit)


def flex_credits(subscription):
    return max(0, int((subscription.metadata or {}).get("flex_credits", 0)))


def require_team_invitations(account_id):
    if not can_invite(account_id):
        raise PermissionDenied({
            "detail": "Workspace invitations require Team or Flex.",
            "code": "PAID_WORKSPACE_REQUIRED",
        })

def can_invite(account_id):
    return active_paid_subscriptions(account_id).exists()


def can_add_project(account_id):
    if not Project.objects.filter(account_id=account_id, is_active=True).exists():
        return True
    for subscription in active_paid_subscriptions(account_id):
        if subscription.plan_code == "team":
            return True
        if flex_credits(subscription) > 0:
            return True
    return False

