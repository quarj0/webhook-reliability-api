from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.webhooks.models import Account, Project

from .authentication import ControlPlaneTokenAuthentication
from .models import AccountMembership, ControlToken

ROLE_LEVEL = {
    AccountMembership.Role.VIEWER: 0,
    AccountMembership.Role.CONTRIBUTOR: 1,
    AccountMembership.Role.DEVELOPER: 2,
    AccountMembership.Role.ADMIN: 3,
    AccountMembership.Role.OWNER: 4,
}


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


def reauthenticate_control_actor(request):
    result = ControlPlaneTokenAuthentication().authenticate(request)
    if (result is None or result[0].pk != request.user.pk
            or result[1].pk != getattr(request.auth, "pk", None)):
        raise AuthenticationFailed("Invalid or expired control-plane token.")
    return result


def revalidate_project_control_actor(request, project, *, minimum_role=None):
    result = reauthenticate_control_actor(request)
    current, member = get_project_membership(result[0], project.pk)
    if (current.account_id != project.account_id
            or current.environment != project.environment
            or current.django_admission_epoch != project.django_admission_epoch):
        raise PermissionDenied("The project scope changed.")
    if minimum_role is not None:
        require_role(member, minimum_role)
    return current, member


def lock_project_control_actor(request, project, *, minimum_role=AccountMembership.Role.DEVELOPER):
    # Existing resource mutations are serialized with account/project
    # admission and current actor/token/member revocation, never stale auth.
    user = get_object_or_404(get_user_model().objects.select_for_update(no_key=True),
                             pk=request.user.pk, is_active=True)
    get_object_or_404(Account.objects.select_for_update(no_key=True),
                      pk=project.account_id, is_active=True)
    current = get_object_or_404(Project.objects.select_for_update(no_key=True),
                                pk=project.pk, account_id=project.account_id,
                                is_active=True, environment=project.environment)
    if current.django_admission_epoch != project.django_admission_epoch:
        raise PermissionDenied("The project scope changed.")
    membership = get_object_or_404(AccountMembership.objects.select_for_update(no_key=True),
                                   account_id=current.account_id,user=user,is_active=True)
    require_role(membership, minimum_role)
    token = ControlToken.objects.select_for_update(no_key=True).filter(
        pk=getattr(request.auth,"pk",None),user=user,
    ).first()
    if token is None:
        raise AuthenticationFailed("Invalid or expired control-plane token.")
    result = reauthenticate_control_actor(request)
    if (result[0].pk,result[1].pk) != (user.pk,token.pk):
        raise AuthenticationFailed("Invalid or expired control-plane token.")
    return current
