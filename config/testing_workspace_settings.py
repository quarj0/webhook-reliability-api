"""Identity of the verified dev deployment, never inferred from a request."""

DEV_API_HOST = "api-dev.hookstride.com"
DEV_FRONTEND_HOST = "hookstride-dev.quarjoba.workers.dev"
DEV_REQUIRED_HOSTS = frozenset((DEV_API_HOST, DEV_FRONTEND_HOST))
DEV_ALLOWED_HOSTS = frozenset(
    (DEV_API_HOST, DEV_FRONTEND_HOST, "localhost", "127.0.0.1", "[::1]", "api"),
)


def workspace_configuration(*, hosts):
    configured = frozenset(hosts)
    return DEV_REQUIRED_HOSTS <= configured <= DEV_ALLOWED_HOSTS
