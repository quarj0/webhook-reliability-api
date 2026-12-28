"""Server-enforced SAML session confinement; never infer scope from identity."""

from django.db import DatabaseError, transaction
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.controlplane.models import UserMFA
from apps.ingress.models import TestingWorkspaceProject
from apps.security.models import WorkspaceSAMLSession
from apps.security.saml_identity import binding_is_current
from apps.webhooks.models import Project

# Default deny for future route additions; project-scoped handlers still enforce roles.
PROJECT_SCOPED_ROUTES = frozenset(
    {
        "control-api-key-scopes",
        "control-portal-sessions",
        "control-billing-audit-export",
        "control-billing-capacity-quote",
        "control-billing-capacity-quote-verify",
        "control-billing-checkout",
        "control-billing-commercial-offer-quote",
        "control-billing-commercial-quote",
        "control-billing-commercial-quote-consent",
        "control-billing-commercial-entitlements",
        "control-billing-custom-intent",
        "control-billing-custom-period",
        "control-billing-custom-quote",
        "control-billing-event-plan-quote",
        "control-billing-event-plan-intent",
        "control-billing-event-plan-purchase",
        "control-billing-flex-checkout",
        "control-billing-overview",
        "control-billing-payment-intent",
        "control-billing-payment-intent-detail",
        "control-billing-pricing-preview",
        "control-billing-pricing-preview-verify",
        "control-billing-renewal",
        "control-billing-usd-checkout",
        "control-billing-usd-quote",
        "control-billing-verify",
        "control-delivery-payload-preview",
        "control-delivery-security",
        "control-destination-delivery",
        "control-destination-detail",
        "control-destination-go-test",
        "control-destination-go-quick-test-session",
        "control-destination-go-test-studio-session",
        "control-destination-list",
        "control-destination-mtls-preparation",
        "control-destination-observability",
        "control-destination-reachability",
        "control-destination-recovery-health",
        "control-destination-rotate",
        "control-polling-consumers",
        "control-polling-consumer",
        "control-polling-credentials",
        "control-polling-credential-rotate",
        "control-polling-credential-revoke",
        "control-inbound-mtls-credential-revoke",
        "control-inbound-mtls-credentials",
        "control-inbound-mtls-readiness",
        "control-incoming-bindings",
        "control-incoming-condition-routes",
        "control-incoming-registration-keys",
        "control-incoming-registration-revoke",
        "control-incoming-route-conditions",
        "control-incoming-route-lifecycle",
        "control-incoming-route-lifecycle-detail",
        "control-incoming-routing-preview",
        "control-incoming-routes",
        "control-incoming-source-detail",
        "control-incoming-source-lifecycle",
        "control-incoming-source-secret",
        "control-incoming-sources",
        "control-project-alert-channel-kind",
        "control-project-alert-channels",
        "control-project-alert-issue",
        "control-project-alert-issue-mute-detail",
        "control-project-alert-issue-mutes",
        "control-project-api-key-delete",
        "control-project-api-key-revoke",
        "control-project-api-key-rotate",
        "control-project-api-keys",
        "control-project-bulk-replay",
        "control-project-delivery-history-revision",
        "control-project-delivery-stats",
        "control-project-delivery-throughput",
        "control-v2-project-advanced-analytics",
        "control-project-delivery-window-metrics",
        "control-project-detail",
        "control-project-event-detail",
        "control-project-event-export",
        "control-project-event-replay",
        "control-project-events",
        "control-project-failure-alert-test",
        "control-project-failure-alerts",
        "control-project-notification-activity",
        "control-project-notification-channel",
        "control-project-recent-alerts",
        "control-project-recovery-alerts",
        "control-project-recovery-settings",
        "control-project-subscription",
        "control-project-usage",
        "control-project-allowance",
        "control-workspace-downgrade",
        "control-workspace-team-renewal",
    }
)


# Testing is a separate, persisted simulation namespace. Never infer access
# from a workspace/project UUID alone or permit future routes by prefix.
TESTING_SCOPED_ROUTES = frozenset(
    {
        "testing-workspace-projects",
        "testing-workspace-project",
        "testing-workspace-simulations",
        "testing-workspace-resource-inventory",
        "testing-workspace-resource-create",
        "testing-workspace-resource-detail",
        "testing-workspace-resource-rotate",
        "testing-workspace-events",
        "testing-workspace-recovery",
        "testing-workspace-key-events",
    }
)


def _validated_saml_scope(token, *, lock=False, account_id=None, membership_id=None):
    if token.mfa_verified_at is None:
        raise AuthenticationFailed("Invalid or revoked workspace session.")
    query = WorkspaceSAMLSession.objects.select_related(
        "binding__membership__user",
        "binding__configuration__account",
    ).filter(token=token)
    if account_id is not None:
        query = query.filter(binding__configuration__account_id=account_id)
    if membership_id is not None:
        query = query.filter(binding__membership_id=membership_id)
    mfa = UserMFA.objects.filter(
        user_id=token.user_id,
        confirmed_at__isnull=False,
        confirmed_at__lte=token.mfa_verified_at,
    )
    if lock:
        query = query.select_for_update(nowait=True)
        mfa = mfa.select_for_update(nowait=True)
    scope = query.first()
    if (
        scope is None
        or scope.configuration_revision != scope.binding.configuration.revision
        or scope.binding.membership.user_id != token.user_id
        or not binding_is_current(scope.binding, timezone.now())
        or not list(mfa[:1])
    ):
        raise AuthenticationFailed("Invalid or revoked workspace session.")
    return scope


def lock_testing_saml_scope(request, token, account_id, membership_id):
    """Revalidate exact SAML trust inside existing Testing workspace transaction."""
    if getattr(request.auth, "saml_account_id", None) != account_id:
        raise PermissionDenied("This Testing workspace is outside the SAML session.")
    try:
        with transaction.atomic():
            _validated_saml_scope(
                token,
                lock=True,
                account_id=account_id,
                membership_id=membership_id,
            )
    except DatabaseError:
        # Contention with a revoker denies rather than waiting with inverted lock order.
        raise AuthenticationFailed("Invalid or revoked workspace session.") from None


def enforce_saml_scope(request, token):
    scope = _validated_saml_scope(token)
    account_id = scope.binding.configuration.account_id
    # Request scope is independent of the authenticated user. Explicit
    # account/project routes are checked here before their view's role test.
    match = request._request.resolver_match
    if match is None or not request.path.startswith("/control/v2/"):
        raise PermissionDenied("This endpoint does not accept workspace SAML sessions.")
    route, params = match.url_name, match.kwargs
    if route in TESTING_SCOPED_ROUTES:
        if params.get("workspace_id") != account_id:
            raise PermissionDenied("This Testing workspace is outside the SAML session.")
        if (
            "project_id" in params
            and not TestingWorkspaceProject.objects.filter(
                pk=params["project_id"],
                account_id=account_id,
            ).exists()
        ):
            raise PermissionDenied("This Testing project is outside the SAML session workspace.")
    elif "project_id" in params:
        if route not in PROJECT_SCOPED_ROUTES:
            raise PermissionDenied("This project endpoint has not been approved for SAML sessions.")
        if not Project.objects.filter(
            pk=params["project_id"],
            account_id=account_id,
            environment=Project.Environment.PRODUCTION,
            is_active=True,
        ).exists():
            raise PermissionDenied("This project is outside the SAML session workspace.")
    elif route in {
        "control-workspace-settings",
        "control-workspace-team",
        "control-workspace-member",
        "control-workspace-invite-resend",
        "control-workspace-revoke",
    }:
        if params.get("account_id") != account_id:
            raise PermissionDenied("This workspace is outside the SAML session.")
    elif route == "control-me" and request.method == "GET":
        pass
    elif route == "control-projects" and request.method in {"GET", "POST", "OPTIONS"}:
        # Listing and creation explicitly check this attribute in their views.
        pass
    elif route == "control-login-metadata" and request.method == "POST":
        # This accepts only a fresh server HMAC for the exact current bearer;
        # it cannot read or mutate another session, account or workspace.
        pass
    elif route == "control-logout" and request.method == "POST":
        pass
    else:
        # Global account security, staff/support operations, management keys,
        # owner transfer and SAML configuration are intentionally excluded.
        raise PermissionDenied("Use your regular sign-in for this account-wide action.")
    token.saml_account_id = account_id
