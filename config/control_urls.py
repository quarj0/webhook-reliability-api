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
    from apps.alerts.incident_api import ProjectIncidentAlertRulesView, ProjectIncidentAlertRuleView
    from apps.ingress.control_api import IncomingBindingDetailView, IncomingRegistrationRotateView
    from apps.ingress.registration import V2RegisterReferenceView

    routes.append(path(
        "control/v2/incoming/register-reference/", V2RegisterReferenceView.as_view(),
        name="control-v2-register-reference",
    ))
    routes.append(path(
        "control/v2/projects/<uuid:project_id>/incoming/registration-keys/<uuid:key_id>/rotate/",
        IncomingRegistrationRotateView.as_view(),
        name="control-v2-incoming-registration-rotate",
    ))
    routes.append(path(
        "control/v2/projects/<uuid:project_id>/incoming/bindings/<uuid:binding_id>/",
        IncomingBindingDetailView.as_view(),
        name="control-v2-incoming-binding-detail",
    ))
    routes.append(path(
        "control/v2/projects/<uuid:project_id>/destinations/<uuid:destination_id>/incident-alert-rules/",
        ProjectIncidentAlertRulesView.as_view(), name="control-project-incident-alert-rules",
    ))
    routes.append(path(
        "control/v2/projects/<uuid:project_id>/destinations/<uuid:destination_id>/"
        "incident-alert-rules/<str:kind>/",
        ProjectIncidentAlertRuleView.as_view(), name="control-project-incident-alert-rule",
    ))
    routes.append(path("control/v2/project-api/", include("apps.api_keys.project_urls")))
    routes.append(path("control/v2/", include("apps.destinations.polling_urls")))
    routes.append(path("control/v2/", include("apps.controlplane.urls")))
    return routes


def exclude_legacy_control_schema(endpoints):
    """Compatibility routes are not part of the canonical public schema."""
    return [endpoint for endpoint in endpoints if not endpoint[0].startswith("/control/v1/")]
