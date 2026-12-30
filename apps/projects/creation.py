"""Explicit project creation shared by the control API and developer console."""

from django.conf import settings
from django.db import transaction
from rest_framework.exceptions import PermissionDenied

from apps.billing.workspace_entitlements import lock_workspace, workspace_project_allowance
from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Account, Project


@transaction.atomic
def create_project(*, account_id, name, slug, environment=Project.Environment.PRODUCTION):
    # Never silently create a Production project for a Testing request.
    # Testing admission requires independent Go authority and accounting.
    if environment != Project.Environment.PRODUCTION:
        raise PermissionDenied({
            "detail": "This execution environment is not yet available.",
            "code": "PROJECT_ENVIRONMENT_UNAVAILABLE",
        })
    lock_workspace(account_id)
    if not Account.objects.filter(pk=account_id, is_active=True).exists():
        raise PermissionDenied("This workspace is no longer active.")
    allowance = workspace_project_allowance(account_id)
    paid = allowance.plan != "free"
    if not allowance.can_create:
        if not paid and allowance.limit == 1:
            # Preserve the existing client-visible Free error.
            raise PermissionDenied({
                "detail": "Free workspaces can have one project. "
                "Delete the existing project or upgrade.",
                "code": "FREE_PROJECT_LIMIT",
            })
        raise PermissionDenied({
            "detail": "This workspace has reached its active project limit.",
            "code": "WORKSPACE_PROJECT_LIMIT",
        })
    project = Project.objects.create(
        account_id=account_id,
        name=name,
        slug=slug,
        environment=environment,
        monthly_event_quota=None if paid else settings.CONTROL_DEFAULT_EVENT_QUOTA,
    )
    ProjectSubscription.objects.create(
        project=project,
        provider=ProjectSubscription.Provider.DIRECT,
        plan_code="free",
        status=ProjectSubscription.Status.ACTIVE,
    )
    return project


def can_add_project(account_id):
    """Compatibility for callers using the older production helper."""
    return workspace_project_allowance(account_id).can_create


provision_project = create_project
