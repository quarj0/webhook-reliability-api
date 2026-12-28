"""Reauthorize actual polling writes under canonical workspace and session locks."""

from django.shortcuts import get_object_or_404
from rest_framework.exceptions import AuthenticationFailed, NotFound, PermissionDenied

from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.models import AccountMembership, ControlToken
from apps.webhooks.models import Project


def polling_scope(request, project_id, *, write=False):
    if not request.path.startswith("/control/v2/"):
        raise NotFound("Polling destination unavailable.")
    project, member = get_project_membership(request.user, project_id)
    if (
        getattr(request.auth, "saml_account_id", None) is not None
        and request.auth.saml_account_id != project.account_id
    ):
        raise PermissionDenied("This project is outside the workspace session.")
    if not write:
        if (
            project.environment != Project.Environment.PRODUCTION
            or not project.django_admission_epoch
        ):
            raise NotFound("Polling destination unavailable.")
        return project

    require_role(member, AccountMembership.Role.DEVELOPER)
    lock_workspace(project.account_id, require_active=True)
    project = get_object_or_404(
        Project.objects.select_for_update().select_related("account"),
        pk=project_id, account_id=project.account_id, is_active=True, account__is_active=True,
        environment=Project.Environment.PRODUCTION, django_admission_epoch__isnull=False,
    )
    member = get_object_or_404(
        AccountMembership.objects.select_for_update(),
        account_id=project.account_id, user=request.user, is_active=True,
    )
    require_role(member, AccountMembership.Role.DEVELOPER)
    # Credential issuance/revocation crosses a second database. Hold the
    # actual authenticated user, token and SAML session through that bounded
    # operation, just as for the private authenticated Go replay bridge.
    token_id = getattr(request.auth, "pk", None)
    token = ControlToken.objects.select_for_update().select_related("user").filter(
        pk=token_id, user_id=request.user.pk,
    ).first()
    if token is None or not token.is_usable():
        raise AuthenticationFailed("Invalid or revoked dashboard session.")
    if token.login_method == ControlToken.LoginMethod.SAML:
        from apps.security.models import WorkspaceSAMLSession
        from apps.security.saml_scope import enforce_saml_scope

        session = WorkspaceSAMLSession.objects.select_for_update().select_related(
            "binding__configuration",
        ).filter(token=token).first()
        if session is None:
            raise AuthenticationFailed("Invalid or revoked workspace session.")
        enforce_saml_scope(request, token)
        if token.saml_account_id != project.account_id:
            raise PermissionDenied("This project is outside the workspace session.")
    verified = ControlPlaneTokenAuthentication().authenticate(request)
    if verified is None or verified[1].pk != token.pk:
        raise AuthenticationFailed("Invalid or revoked dashboard session.")
    return project
