"""Verify the dev-only Testing workspace commissioning boundary."""

from django.core.exceptions import ImproperlyConfigured

STAGE_MARKER = "coolify-backend-dev"
DEV_API_HOST = "api-dev.hookstride.com"
DEV_FRONTEND_HOST = "hookstride-dev.quarjoba.workers.dev"
DEV_ALLOWED_HOSTS = frozenset(
    (DEV_API_HOST, DEV_FRONTEND_HOST, "localhost", "127.0.0.1", "[::1]", "api"),
)


def workspace_configuration(*, marker, enabled, hosts):
    if not marker:
        if enabled:
            raise ImproperlyConfigured("Testing workspace configuration requires a staging marker.")
        return False
    if marker != STAGE_MARKER or DEV_API_HOST not in hosts or set(hosts) - DEV_ALLOWED_HOSTS:
        raise ImproperlyConfigured("Testing workspaces require the verified backend-dev host.")
    return True
