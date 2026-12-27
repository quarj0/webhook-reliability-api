"""Default-deny route and resource confinement for browser-authorized CLI tokens."""

from uuid import UUID

from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.controlplane.models import CLIDeviceGrant, UserMFA
from apps.webhooks.models import Project

# Explicit methods for existing CLI commands. New endpoints are not implicitly
# granted, including account security, team mutation, payments and staff tools.
PROJECT_METHODS = {
    "control-project-detail": {"GET", "PATCH"},
    "control-destination-list": {"GET", "POST"},
    "control-destination-detail": {"PATCH"},
    "control-project-events": {"GET"},
    "control-project-event-detail": {"GET"},
    "control-project-event-export": {"GET"},
    "control-project-delivery-stats": {"GET"},
    "control-project-delivery-window-metrics": {"GET"},
    "control-project-api-keys": {"GET"},
    "control-billing-overview": {"GET"},
    "control-incoming-sources": {"GET"},
    "control-incoming-routes": {"GET"},
    "control-incoming-bindings": {"GET"},
    "control-incoming-registration-keys": {"GET"},
    "control-cli-local-sessions": {"GET", "POST"},
    "control-cli-local-poll": {"POST"},
    "control-cli-local-revoke": {"POST"},
    "control-cli-local-ack": {"POST"},
}

# The action API's typed preview+confirm mechanism is retained for project
# operations only; privileged account/team/payment/credential actions are not.
CLI_ACTIONS = frozenset(
    {
        "source.create",
        "source.update",
        "source.delete",
        "route.create",
        "route.update",
        "route.delete",
        "destination.create",
        "destination.update",
        "destination.delete",
        "project.create",
        "project.update",
        "project.configure",
        "destination.delivery",
        "binding.create",
        "event.test",
        "event.replay",
    }
)


def _uuid(value):
    try:
        return UUID(str(value))
    except ValueError, TypeError, AttributeError:
        return None


def _project_in_workspace(project_id, workspace_id):
    project = _uuid(project_id)
    return (
        project is not None
        and Project.objects.filter(
            pk=project,
            account_id=workspace_id,
            is_active=True,
            environment=Project.Environment.PRODUCTION,
        ).exists()
    )


def enforce_cli_device_scope(request, token):
    grant = (
        CLIDeviceGrant.objects.select_related("membership__account", "inspected_session")
        .filter(
            token=token,
            consumed_at__isnull=False,
            approved_at__isnull=False,
            denied_at__isnull=True,
            membership__isnull=False,
        )
        .first()
    )
    if (
        grant is None
        or grant.inspected_session is None
        or grant.inspected_session.user_id != token.user_id
        or grant.membership.user_id != token.user_id
        or grant.membership.account_id != grant.workspace_id
        or not grant.membership.is_active
        or not grant.membership.account.is_active
        or grant.membership.role != grant.approved_role
        or token.mfa_verified_at is None
        or not UserMFA.objects.filter(
            user_id=token.user_id,
            confirmed_at__isnull=False,
            confirmed_at__lte=token.mfa_verified_at,
        ).exists()
    ):
        raise AuthenticationFailed("CLI access expired or changed. Sign in again.")

    workspace = grant.workspace_id
    match = getattr(getattr(request, "_request", request), "resolver_match", None)
    if match is None or not request.path.startswith("/control/v2/"):
        raise PermissionDenied("This endpoint does not accept CLI browser sessions.")
    route, params, method = match.url_name, match.kwargs, request.method
    if "project_id" in params:
        if method not in PROJECT_METHODS.get(route, set()) or not _project_in_workspace(
            params["project_id"], workspace
        ):
            raise PermissionDenied(
                "This project operation is outside the authorized CLI workspace."
            )
    elif (
        route == "control-me"
        and method == "GET"
        or route == "control-logout"
        and method == "POST"
        or route == "control-projects"
        and method == "GET"
    ):
        pass
    elif route == "control-projects" and method == "POST":
        if not isinstance(request.data, dict) or _uuid(request.data.get("account_id")) != workspace:
            raise PermissionDenied("This workspace is outside the CLI session.")
    elif route == "support-workspaces" and method == "GET":
        pass
    elif route == "support-project-actions" and method == "GET":
        if not _project_in_workspace(request.query_params.get("project_id"), workspace):
            raise PermissionDenied("This project is outside the CLI session.")
    elif route in {"support-action-preview", "support-action-confirm"} and method == "POST":
        data = request.data
        action = data.get("action") if isinstance(data, dict) else None
        if not isinstance(action, str) or action not in CLI_ACTIONS:
            raise PermissionDenied("This action is outside CLI browser authorization.")
        if action == "project.create":
            payload = data.get("payload")
            if not isinstance(payload, dict) or _uuid(payload.get("account_id")) != workspace:
                raise PermissionDenied("This workspace is outside the CLI session.")
        elif not _project_in_workspace(data.get("project_id"), workspace):
            raise PermissionDenied("This project is outside the CLI session.")
    else:
        raise PermissionDenied(
            "This operation requires the dashboard or an explicitly managed credential."
        )

    # Views which list/create resources without a UUID in the route apply
    # this server-derived scope. It is never read from request parameters.
    token.cli_workspace_id = workspace
