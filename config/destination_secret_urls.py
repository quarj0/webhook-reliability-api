"""Canonical dashboard step-up routes; no v1 aliases."""

from django.urls import path

from apps.destinations.api_views import (
    DestinationDashboardRevealSecretView,
    DestinationDashboardRotateSecretView,
    DestinationDashboardSecretChallengeView,
)

urlpatterns = [
    path(
        "control/v2/projects/<uuid:project_id>/destinations/"
        "<uuid:destination_id>/dashboard-secret-challenge/",
        DestinationDashboardSecretChallengeView.as_view(),
        name="destination-dashboard-secret-challenge",
    ),
    path(
        "control/v2/projects/<uuid:project_id>/destinations/"
        "<uuid:destination_id>/dashboard-reveal-secret/",
        DestinationDashboardRevealSecretView.as_view(),
        name="destination-dashboard-reveal-secret",
    ),
    path(
        "control/v2/projects/<uuid:project_id>/destinations/"
        "<uuid:destination_id>/dashboard-rotate-secret/",
        DestinationDashboardRotateSecretView.as_view(),
        name="destination-dashboard-rotate-secret",
    ),
]
