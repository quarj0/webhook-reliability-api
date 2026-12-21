"""Server-enforced SAML session confinement; never infer scope from identity."""

from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.controlplane.models import UserMFA
from apps.security.models import WorkspaceSAMLSession
from apps.security.saml_identity import binding_is_current
from apps.webhooks.models import Project

# Default deny for future route additions; project-scoped handlers still enforce roles.
PROJECT_SCOPED_ROUTES = frozenset(
    {
        "control-api-key-scopes",
        "control-billing-checkout",
        "control-billing-flex-checkout",
        "control-billing-overview",
        "control-billing-renewal",
        "control-billing-usd-checkout",
        "control-billing-usd-quote",
        "control-billing-verify",
        "control-delivery-payload-preview",
        "control-destination-delivery",
        "control-destination-detail",
        "control-destination-go-test",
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
        "control-workspace-team-renewal",
    }
)


def enforce_saml_scope(request, token):
    scope = (
        WorkspaceSAMLSession.objects.select_related(
            "binding__membership__user",
            "binding__configuration__account",
        )
        .filter(token=token)
        .first()
    )
    if (
        scope is None
        or scope.configuration_revision != scope.binding.configuration.revision
        or scope.binding.membership.user_id != token.user_id
        or not binding_is_current(scope.binding, timezone.now())
        or token.mfa_verified_at is None
        or not UserMFA.objects.filter(
            user_id=token.user_id,
            confirmed_at__isnull=False,
            confirmed_at__lte=token.mfa_verified_at,
        ).exists()
    ):
        raise AuthenticationFailed("Invalid or revoked workspace session.")
    account_id = scope.binding.configuration.account_id
    # Request scope is independent of the authenticated user. Explicit
    # account/project routes are checked here before their view's role test.
    match = request._request.resolver_match
    if match is None or not request.path.startswith("/control/v2/"):
        raise PermissionDenied("This endpoint does not accept workspace SAML sessions.")
    route, params = match.url_name, match.kwargs
    if "project_id" in params:
        if route not in PROJECT_SCOPED_ROUTES:
            raise PermissionDenied("This project endpoint has not been approved for SAML sessions.")
        if not Project.objects.filter(
            pk=params["project_id"],
            account_id=account_id,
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
