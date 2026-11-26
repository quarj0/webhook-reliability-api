"""Explicit project creation shared by the control API and developer console."""

from django.conf import settings
from django.db import transaction
from rest_framework.exceptions import PermissionDenied

from apps.billing.workspace_entitlements import active_paid_subscriptions, lock_workspace
from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Project


@transaction.atomic
def create_project(*, account_id, name, slug):
    lock_workspace(account_id)
    paid = active_paid_subscriptions(account_id).exists()
    if not paid and Project.objects.filter(account_id=account_id, is_active=True).exists():
        raise PermissionDenied({
            "detail": "Free workspaces can have one active project.",
            "code": "FREE_PROJECT_LIMIT",
        })
    project = Project.objects.create(
        account_id=account_id,
        name=name,
        slug=slug,
        monthly_event_quota=None if paid else settings.CONTROL_DEFAULT_EVENT_QUOTA,
    )
    ProjectSubscription.objects.create(
        project=project,
        provider=ProjectSubscription.Provider.DIRECT,
        plan_code="free",
        status=ProjectSubscription.Status.ACTIVE,
    )
    return project
