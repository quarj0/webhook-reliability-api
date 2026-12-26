from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied

from apps.webhooks.models import Project

from .models import AccountMembership

ROLE_LEVEL = {
    AccountMembership.Role.VIEWER: 0,
    AccountMembership.Role.CONTRIBUTOR: 1,
    AccountMembership.Role.DEVELOPER: 2,
    AccountMembership.Role.ADMIN: 3,
    AccountMembership.Role.OWNER: 4,
}


def workspace_project_inventory(account_ids, environment):
    """Active projects visible through already-authorized active memberships."""
    return Project.objects.filter(
        account_id__in=account_ids, account__is_active=True,
        is_active=True, environment=environment,
    )


def get_project_membership(user, project_id) -> tuple[Project, AccountMembership]:
    project = get_object_or_404(
        Project.objects.select_related("account").prefetch_related("subscription"),
        id=project_id,
        is_active=True,
        account__is_active=True,
        account__memberships__user=user,
        account__memberships__is_active=True,
    )
    membership = AccountMembership.objects.get(
        account=project.account,
        user=user,
        is_active=True,
    )
    return project, membership


def require_role(membership: AccountMembership, minimum_role: str) -> None:
    if ROLE_LEVEL[membership.role] < ROLE_LEVEL[minimum_role]:
        raise PermissionDenied("Your account role does not allow this action.")
