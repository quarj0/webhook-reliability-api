"""Version the control-plane contract independently of Go's webhook API."""

from django.conf import settings
from django.urls import include, path


def control_urlpatterns():
    """Use identical views and authorization; never redirect authenticated writes."""
    routes = []
    if settings.CONTROL_V1_COMPAT_ENABLED:
        # A separate reverse namespace prevents generating new v1 links.
        routes.append(path(
            "control/v1/",
            include(("apps.controlplane.urls", "legacy_control"), namespace="legacy_control"),
        ))
    routes.append(path("control/v2/project-api/", include("apps.api_keys.project_urls")))
    routes.append(path("control/v2/", include("apps.destinations.polling_urls")))
    routes.append(path("control/v2/", include("apps.destinations.studio_urls")))
    routes.append(path("control/v2/", include("apps.controlplane.urls")))
    return routes


def exclude_legacy_control_schema(endpoints):
    """Compatibility routes are not part of the canonical public schema."""
    return [endpoint for endpoint in endpoints if not endpoint[0].startswith("/control/v1/")]
