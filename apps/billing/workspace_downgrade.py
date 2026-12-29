"""Workspace Team non-renewal, without rewriting any paid or Go grant history."""

from datetime import UTC, datetime, time, timedelta

from django.db import DatabaseError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.billing.enterprise_contracts import active_enterprise_contract
from apps.billing.go_escrow_balances import refunds_requiring_review
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.renewal import _unresolved_event_payment_records, workspace_team_change
from apps.billing.workspace_entitlements import commercial_plan, lock_workspace
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.security.mfa_policy import deferred_enrollment
from apps.security.saml_scope import _validated_saml_scope
from apps.webhooks.models import Project


def _next_utc_month(value):
    day = value.astimezone(UTC).date().replace(day=1)
    first = (day + timedelta(days=32)).replace(day=1)
    return datetime.combine(first, time.min, UTC)


def workspace_downgrade_state(workspace_id, *, team=None, plan=None):
    """Return the exact interim billing capability, never a synthetic grant."""
    team = workspace_team_change(workspace_id) if team is None else team
    plan = commercial_plan(workspace_id) if plan is None else plan
    end = team["paid_until"]
    now = timezone.now()
    allocation = WorkspaceGoAllocation.objects.filter(
        workspace_id=workspace_id,
        target_id__isnull=False,
        source=WorkspaceGoAllocation.Source.TEAM,
        month=now.astimezone(UTC).date().replace(day=1),
    )
    commissioned = allocation.exists() or Project.objects.filter(
        account_id=workspace_id, is_active=True, environment=Project.Environment.PRODUCTION,
        django_admission_epoch__isnull=False,
    ).exists()
    possible_wait = None
    if plan == "team" and end and commissioned:
        instant = end.astimezone(UTC)
        if instant.day != 1 or instant.time() != time.min:
            possible_wait = _next_utc_month(end)

    pending = _unresolved_event_payment_records().filter(
        subscription__project__account_id=workspace_id,
        subscription__project__environment=Project.Environment.PRODUCTION,
    ).exists()
    disputed = refunds_requiring_review().filter(
        billing_record__subscription__project__account_id=workspace_id,
    ).exists()
    if plan == "custom":
        state = "contract_managed"
        contract = active_enterprise_contract(workspace_id)
        end = contract.valid_until if contract is not None else None
    elif plan == "flex" or team["next_plan"] == "flex":
        state = "retain_flex"
    elif ProjectSubscription.objects.filter(
        project__account_id=workspace_id, project__environment=Project.Environment.PRODUCTION,
        provider=ProjectSubscription.Provider.DIRECT,
    ).filter(
        Q(plan_code="flex")
        # A Flex purchase can survive in metadata on the same subscription
        # after Team activation. Never advertise those credits as spendable
        # or promise an unconditional Free fallback while they are dormant.
        | Q(plan_code__in=["team", "free"], metadata__flex_credits__gt=0)
    ).exists():
        # The legacy entitlement deliberately suspends default Free authority
        # after an inactive direct Flex history. Do not market a Free fallback
        # or discard those credits while that historical state is unresolved.
        state = "flex_reconciliation_required"
    elif pending or disputed:
        state = "payment_pending"
    elif plan == "team" and team["active"]:
        if end is None:
            state = "no_period_end"
        else:
            state = "available" if team["renewal_configured"] else "nonrenewing"
    elif plan == "free" and allocation.exists():
        # The legacy single allocation per workspace/calendar month cannot
        # reserve a second Free grant after an expired Team grant, even if
        # that Team grant has been correctly sealed/reconciled. Never claim
        # intake restored, or destroy its historical paid provenance.
        state = "reconciliation_pending"
        possible_wait = _next_utc_month(now)
        end = allocation.order_by("-expires_at").values_list("expires_at", flat=True).first()
    else:
        state = "current_free"
    return {
        "schema": "team-downgrade-v1",
        "target_plan": "free",
        "current_plan": plan,
        "state": state,
        "paid_until": end,
        "possible_go_wait_until": possible_wait,
    }


def lock_workspace_renewal_owner(request, project_id):
    """Recheck owner identity, tenant, session and revocable MFA/SAML at the write."""
    first = get_object_or_404(
        Project.objects.only("pk", "account_id"),
        pk=project_id, is_active=True, environment=Project.Environment.PRODUCTION,
        account__is_active=True, account__memberships__user=request.user,
        account__memberships__role=AccountMembership.Role.OWNER,
        account__memberships__is_active=True,
    )
    if not isinstance(request.auth, ControlToken):
        raise PermissionDenied("A current Control session is required.")
    lock_workspace(first.account_id, require_active=True)
    try:
        with transaction.atomic():
            project = get_object_or_404(
                Project.objects.select_for_update(nowait=True),
                pk=project_id, account_id=first.account_id, is_active=True,
                environment=Project.Environment.PRODUCTION,
            )
            member = get_object_or_404(
                AccountMembership.objects.select_for_update(nowait=True),
                account_id=project.account_id, user_id=request.user.pk, is_active=True,
                role=AccountMembership.Role.OWNER,
            )
            token = (
                ControlToken.objects.select_related("user")
                .select_for_update(nowait=True)
                .filter(pk=request.auth.pk, user_id=request.user.pk, purpose="")
                .first()
            )
            if token is None or not token.is_usable():
                raise PermissionDenied("The authenticated session is unavailable.")
            mfa = UserMFA.objects.select_for_update(nowait=True).filter(user=token.user).first()
            if token.dashboard_without_mfa:
                if mfa is None or not deferred_enrollment(token.user):
                    raise PermissionDenied("Sign in again to verify your authenticator.")
            elif (
                token.mfa_verified_at is None or mfa is None or mfa.confirmed_at is None
                or mfa.confirmed_at > token.mfa_verified_at
            ):
                raise PermissionDenied("MFA-verified owner access is required.")
            if token.login_method == ControlToken.LoginMethod.SAML:
                if getattr(request.auth, "saml_account_id", None) != project.account_id:
                    raise PermissionDenied("This workspace is outside the SAML session.")
                _validated_saml_scope(
                    token, lock=True, account_id=project.account_id, membership_id=member.pk,
                )
            return project
    except DatabaseError:
        raise PermissionDenied("The authenticated workspace session is unavailable.") from None
