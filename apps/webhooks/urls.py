from django.urls import include, path

from apps.billing.usd_checkout_api import PublicUsdOffersView

from .fanout import EventFanoutView
from .views import (
    DeliveryStatsView,
    DeliveryWindowMetricsView,
    EndpointDetailView,
    EndpointListCreateView,
    EndpointRotateSecretView,
    EventDetailView,
    EventListView,
    EventReplayView,
    ProjectDetailView,
    UsageView,
)

urlpatterns = [
    path("", include("apps.ingress.urls")),
    path("billing/usd-offers/", PublicUsdOffersView.as_view(), name="public-usd-offers"),
    path("project/", ProjectDetailView.as_view(), name="project-detail"),
    path("usage/", UsageView.as_view(), name="usage"),
    path("endpoints/", EndpointListCreateView.as_view(), name="endpoint-list-create"),
    path("endpoints/<uuid:id>/", EndpointDetailView.as_view(), name="endpoint-detail"),
    path(
        "endpoints/<uuid:id>/rotate-secret/",
        EndpointRotateSecretView.as_view(),
        name="endpoint-rotate-secret",
    ),
    path("events/", EventListView.as_view(), name="event-list-create"),
    path("events/fanout/", EventFanoutView.as_view(), name="event-fanout"),
    path("events/<uuid:id>/", EventDetailView.as_view(), name="event-detail"),
    path("events/<uuid:id>/replay/", EventReplayView.as_view(), name="event-replay"),
    path("stats/", DeliveryStatsView.as_view(), name="delivery-stats"),
    path("delivery-metrics/", DeliveryWindowMetricsView.as_view(), name="delivery-window-metrics"),
]
