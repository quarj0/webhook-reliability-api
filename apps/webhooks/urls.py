from django.urls import path

from .views import DeliveryStatsView, EndpointListCreateView, EventDetailView, EventListView

urlpatterns = [
    path("endpoints/", EndpointListCreateView.as_view(), name="endpoint-list-create"),
    path("events/", EventListView.as_view(), name="event-list-create"),
    path("events/<uuid:id>/", EventDetailView.as_view(), name="event-detail"),
    path("stats/", DeliveryStatsView.as_view(), name="delivery-stats"),
]
