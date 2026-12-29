"""Version the control-plane contract independently of Go's webhook API."""

from django.conf import settings
from django.urls import include, path


def control_urlpatterns():
    """Use identical views and authorization; never redirect authenticated writes."""
    routes = []
    if settings.CONTROL_V1_COMPAT_ENABLED:
        # A separate reverse namespace prevents generating new v1 links.
        routes.append(
            path(
                "control/v1/",
                include(("apps.controlplane.urls", "legacy_control"), namespace="legacy_control"),
            )
        )
    from apps.destinations.api_views import (
        DestinationDashboardRevealSecretView,
        DestinationDashboardRotateSecretView,
        DestinationDashboardSecretChallengeView,
    )
    from apps.events.advanced_analytics import ProjectAdvancedAnalyticsView
    from apps.ingress.control_api import IncomingBindingDetailView, IncomingRegistrationRotateView
    from apps.ingress.registration import V2RegisterReferenceView
    from apps.projects.api_views import ProjectAllowanceView
    from apps.security.cli_device_api import (
        CLIDeviceDecideView,
        CLIDeviceInspectView,
        CLIDevicePollView,
        CLIDeviceStartView,
    )

    routes.extend(
        [
            path(
                "control/v2/auth/cli/device/start/",
                CLIDeviceStartView.as_view(),
                name="control-cli-device-start",
            ),
            path(
                "control/v2/auth/cli/device/poll/",
                CLIDevicePollView.as_view(),
                name="control-cli-device-poll",
            ),
            path(
                "control/v2/auth/cli/device/inspect/",
                CLIDeviceInspectView.as_view(),
                name="control-cli-device-inspect",
            ),
            path(
                "control/v2/auth/cli/device/decide/",
                CLIDeviceDecideView.as_view(),
                name="control-cli-device-decide",
            ),
        ]
    )
    routes.extend(
        [
            path(
                "control/v2/projects/<uuid:project_id>/destinations/"
                "<uuid:destination_id>/dashboard-secret-challenge/",
                DestinationDashboardSecretChallengeView.as_view(),
                name="control-destination-dashboard-challenge",
            ),
            path(
                "control/v2/projects/<uuid:project_id>/destinations/"
                "<uuid:destination_id>/dashboard-reveal-secret/",
                DestinationDashboardRevealSecretView.as_view(),
                name="control-destination-dashboard-reveal",
            ),
            path(
                "control/v2/projects/<uuid:project_id>/destinations/"
                "<uuid:destination_id>/dashboard-rotate-secret/",
                DestinationDashboardRotateSecretView.as_view(),
                name="control-destination-dashboard-rotate",
            ),
        ]
    )
    routes.append(
        path(
            "control/v2/projects/<uuid:project_id>/allowance/",
            ProjectAllowanceView.as_view(),
            name="control-project-allowance",
        )
    )
    routes.append(
        path(
            "control/v2/projects/<uuid:project_id>/advanced-analytics/",
            ProjectAdvancedAnalyticsView.as_view(),
            name="control-v2-project-advanced-analytics",
        )
    )
    routes.append(
        path(
            "control/v2/incoming/register-reference/",
            V2RegisterReferenceView.as_view(),
            name="control-v2-register-reference",
        )
    )
    routes.append(
        path(
            "control/v2/projects/<uuid:project_id>/incoming/registration-keys/<uuid:key_id>/rotate/",
            IncomingRegistrationRotateView.as_view(),
            name="control-v2-incoming-registration-rotate",
        )
    )
    routes.append(
        path(
            "control/v2/projects/<uuid:project_id>/incoming/bindings/<uuid:binding_id>/",
            IncomingBindingDetailView.as_view(),
            name="control-v2-incoming-binding-detail",
        )
    )
    routes.append(path("control/v2/", include("apps.billing.capacity_quote_urls")))
    routes.append(path("control/v2/project-api/", include("apps.api_keys.project_urls")))
    routes.append(path("control/v2/", include("apps.destinations.polling_urls")))
    routes.append(path("control/v2/", include("apps.destinations.studio_urls")))
    routes.append(path("control/v2/", include("apps.destinations.portal_urls")))
    routes.append(path("control/v2/", include("apps.controlplane.urls")))
    return routes


def exclude_legacy_control_schema(endpoints):
    """Compatibility routes are not part of the canonical public schema."""
    return [endpoint for endpoint in endpoints if not endpoint[0].startswith("/control/v1/")]
