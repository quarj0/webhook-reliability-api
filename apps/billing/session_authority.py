"""Transaction-bound Control session revalidation for owner billing operations."""

from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from rest_framework.exceptions import AuthenticationFailed, NotFound, PermissionDenied

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.security.mfa_policy import deferred_enrollment
from apps.security.saml_scope import _validated_saml_scope
from apps.webhooks.models import Project

from .workspace_entitlements import lock_workspace


def locked_billing_owner(actor, auth, project_id, *, workspace_id=None):
    """Recheck exact owner and session after the workspace lock, before billing writes.

    The caller keeps this transaction open through the action or receipt construction.
    Never hold these locks during external provider I/O. Follow the account session
    revocation and Testing lock order: actor, workspace, membership, token, SAML scope.
    """
    user = (
        get_user_model().objects.select_for_update()
        .filter(pk=actor.pk, is_active=True)
        .first()
    )
    if user is None:
        raise AuthenticationFailed("Session expired or revoked.")
    hint = Project.objects.filter(
        pk=project_id,
        is_active=True,
        environment=Project.Environment.PRODUCTION,
        account__is_active=True,
        account__memberships__user_id=user.pk,
        account__memberships__is_active=True,
        account__memberships__role=AccountMembership.Role.OWNER,
    ).values_list("account_id", flat=True).first()
    if hint is None or (workspace_id is not None and hint != workspace_id):
        raise NotFound()
    lock_workspace(hint, require_active=True)
    member = (
        AccountMembership.objects.select_for_update()
        .filter(
            account_id=hint,
            user_id=user.pk,
            is_active=True,
            role=AccountMembership.Role.OWNER,
        )
        .first()
    )
    if member is None:
        raise NotFound()
    project = Project.objects.select_related("subscription").filter(
        pk=project_id,
        account_id=hint,
        is_active=True,
        environment=Project.Environment.PRODUCTION,
    ).first()
    if project is None:
        raise NotFound()

    # Authentication previously validated the raw credential; reload precisely its
    # persisted identity rather than borrowing another session of the same user.
    if not isinstance(auth, ControlToken):
        raise AuthenticationFailed("Session expired or revoked.")
    token = (
        ControlToken.objects.select_for_update()
        .filter(pk=auth.pk, user_id=user.pk)
        .first()
    )
    if (
        token is None
        or not token.is_usable()
        or token.token_hash != auth.token_hash
        or token.login_method != auth.login_method
    ):
        raise AuthenticationFailed("Session expired or revoked.")
    if token.dashboard_without_mfa:
        if not deferred_enrollment(user):
            raise AuthenticationFailed("Sign in again to verify your authenticator.")
    elif token.mfa_verified_at is None or not UserMFA.objects.filter(
        user_id=user.pk, confirmed_at__isnull=False,
    ).exists():
        raise AuthenticationFailed("Privileged API access requires an MFA-verified token.")

    if token.login_method == ControlToken.LoginMethod.SAML:
        if getattr(auth, "saml_account_id", None) != hint:
            raise PermissionDenied("This project is outside the SAML session workspace.")
        # SAML revocation can acquire related rows in another order. Use the
        # established nowait validation/savepoint and fail closed on contention.
        try:
            with transaction.atomic():
                _validated_saml_scope(
                    token, lock=True, account_id=hint, membership_id=member.pk
                )
        except DatabaseError:
            raise AuthenticationFailed("Invalid or revoked workspace session.") from None
    return project
