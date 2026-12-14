from django.urls import path

from .rapidapi_views import (
    RapidDeliveryStatsView,
    RapidEndpointDetailView,
    RapidEndpointListCreateView,
    RapidEndpointRotateSecretView,
    RapidEventDetailView,
    RapidEventListView,
    RapidEventReplayView,
    RapidProjectDetailView,
    RapidUsageView,
)

urlpatterns = [
    path("project/", RapidProjectDetailView.as_view(), name="rapidapi-project-detail"),
    path("usage/", RapidUsageView.as_view(), name="rapidapi-usage"),
    path(
        "endpoints/",
        RapidEndpointListCreateView.as_view(),
        name="rapidapi-endpoint-list-create",
    ),
    path(
        "endpoints/<uuid:id>/",
        RapidEndpointDetailView.as_view(),
        name="rapidapi-endpoint-detail",
    ),
    path(
        "endpoints/<uuid:id>/rotate-secret/",
        RapidEndpointRotateSecretView.as_view(),
        name="rapidapi-endpoint-rotate-secret",
    ),
    path("events/", RapidEventListView.as_view(), name="rapidapi-event-list-create"),
    path(
        "events/<uuid:id>/",
        RapidEventDetailView.as_view(),
        name="rapidapi-event-detail",
    ),
    path(
        "events/<uuid:id>/replay/",
        RapidEventReplayView.as_view(),
        name="rapidapi-event-replay",
    ),
    path("stats/", RapidDeliveryStatsView.as_view(), name="rapidapi-delivery-stats"),
]
