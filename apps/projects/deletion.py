"""Owner-initiated project deletion with delivery and billing history retention."""

from django.db import transaction
from django.http import Http404
from django.utils import timezone

from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import WorkspaceAuditEvent
from apps.webhooks.models import Project


@transaction.atomic
def deactivate_project(*, project, actor):
    """Deactivate an authorized project and record the action in one commit."""
    lock_workspace(project.account_id)
    changed = Project.objects.filter(pk=project.pk, is_active=True).update(
        is_active=False, updated_at=timezone.now()
    )
    if not changed:
        raise Http404("Project not found.")
    WorkspaceAuditEvent.objects.create(
        account_id=project.account_id,
        actor=actor,
        action="project.deleted",
        subject=str(project.pk),
    )
