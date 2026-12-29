"""Fresh original browser/control bearer and exact project/member continuity for V3 reads."""
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.controlplane.access import get_project_membership
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.webhooks.models import Project


def current_scope(request, project_id):
    project, member = get_project_membership(request.user, project_id)
    if project.environment != Project.Environment.PRODUCTION or not project.is_active:
        raise PermissionDenied("This read requires a Production project.")
    return project, member


def revalidate_scope(request, project, member):
    fresh = ControlPlaneTokenAuthentication().authenticate(request)
    if fresh is None or (fresh[0].pk, fresh[1].pk) != (request.user.pk, request.auth.pk):
        raise AuthenticationFailed("Invalid or expired control-plane token.")
    current, membership = get_project_membership(fresh[0], project.pk)
    if (current.account_id != project.account_id or current.environment != project.environment
            or not current.is_active
            or current.django_admission_epoch != project.django_admission_epoch
            or membership.pk != member.pk or membership.user_id != member.user_id
            or membership.role != member.role):
        raise PermissionDenied("Dashboard scope changed during the read.")
    return current, membership
