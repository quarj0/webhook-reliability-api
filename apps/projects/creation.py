"""Explicit project creation shared by the control API and developer console."""

from uuid import uuid4

from django.conf import settings
from django.db import connection, transaction
from rest_framework.exceptions import PermissionDenied

from apps.billing.workspace_entitlements import (
    WorkspacePlanUnavailable,
    lock_workspace,
    workspace_project_allowance,
)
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
    if connection.vendor=="postgresql":
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                (f"hookstride-go-escrow:{account_id}",),
            )
    lock_workspace(account_id)
    if not Account.objects.filter(pk=account_id, is_active=True).exists():
        raise PermissionDenied("This workspace is no longer active.")
    allowance = workspace_project_allowance(account_id)
    if not allowance.available:
        raise WorkspacePlanUnavailable()
    paid = allowance.plan != "free"
    if not allowance.can_create:
        if not paid:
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
    # New projects in a versioned-funded workspace cannot admit old Django
    # events before scoped target publication. This is identity lineage, not
    # a customer switch or a grant.
    from apps.billing.event_plan_runtime import versioned_workspace_resource_plan

    versioned=versioned_workspace_resource_plan(account_id)
    if versioned is not None and versioned[0]=="unavailable":
        raise WorkspacePlanUnavailable()
    project = Project.objects.create(
        account_id=account_id,
        name=name,
        slug=slug,
        environment=environment,
        monthly_event_quota=None if paid else settings.CONTROL_DEFAULT_EVENT_QUOTA,
        django_admission_epoch=uuid4() if versioned is not None else None,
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
