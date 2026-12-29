"""Owner-initiated project deletion with delivery and billing history retention."""

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import AccountMembership, WorkspaceAuditEvent
from apps.destinations.models import StudioDraft
from apps.webhooks.models import Project


@transaction.atomic
def deactivate_project(*, project, actor, confirmation_name=None):
    """Deactivate an authorized project and record the action in one commit."""
    lock_workspace(project.account_id)
    project = Project.objects.select_for_update().filter(
        pk=project.pk, is_active=True, account__is_active=True,
    ).first()
    if project is None:
        raise Http404("Project not found.")
    if not AccountMembership.objects.filter(
        account_id=project.account_id, user=actor,
        role=AccountMembership.Role.OWNER, is_active=True,
    ).exists():
        raise PermissionDenied("Only workspace owners can delete projects.")
    if not isinstance(confirmation_name, str) or confirmation_name != project.name:
        raise ValidationError({"confirmation_name": "Enter the exact project name."})
    changed = Project.objects.filter(pk=project.pk, is_active=True).update(
        is_active=False, updated_at=timezone.now()
    )
    if not changed:
        raise Http404("Project not found.")
    StudioDraft.objects.filter(project=project).delete()
    WorkspaceAuditEvent.objects.create(
        account_id=project.account_id,
        actor=actor,
        action="project.deleted",
        subject=str(project.pk),
    )
