"""Verify the dev-only Testing workspace commissioning boundary."""

from uuid import UUID

from django.core.exceptions import ImproperlyConfigured

STAGE_MARKER = "coolify-backend-dev"
DEV_API_HOST = "api-dev.hookstride.com"
DEV_ALLOWED_HOSTS = frozenset((DEV_API_HOST, "localhost", "127.0.0.1", "[::1]", "api"))


def workspace_configuration(*, marker, enabled, hosts, workspaces):
    if not marker:
        if enabled or workspaces:
            raise ImproperlyConfigured("Testing workspace configuration requires a staging marker.")
        return False, frozenset()
    if marker != STAGE_MARKER or DEV_API_HOST not in hosts or set(hosts) - DEV_ALLOWED_HOSTS:
        raise ImproperlyConfigured("Testing workspaces require the verified backend-dev host.")
    try:
        workspace_ids = frozenset(UUID(value.strip()) for value in workspaces.split(",") if value)
    except ValueError as exc:
        raise ImproperlyConfigured("Invalid Testing workspace allowlist.") from exc
    if len(workspace_ids) > 20 or (enabled and not workspace_ids):
        raise ImproperlyConfigured("Set an explicit Testing workspace allowlist of 1 to 20 UUIDs.")
    return True, workspace_ids
