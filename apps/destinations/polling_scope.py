"""Use the same project, token and membership locks as other v2 mutations."""

from rest_framework.exceptions import NotFound

from apps.controlplane.access import get_project_membership, lock_project_control_actor
from apps.webhooks.models import Project


def polling_scope(request, project_id, *, write=False):
    if not request.path.startswith("/control/v2/"):
        raise NotFound("Polling destination unavailable.")
    project, _ = get_project_membership(request.user, project_id)
    if project.environment != Project.Environment.PRODUCTION or not project.django_admission_epoch:
        raise NotFound("Polling destination unavailable.")
    if write:
        return lock_project_control_actor(request, project)
    return project
