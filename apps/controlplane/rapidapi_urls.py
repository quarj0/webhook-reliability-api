from django.urls import path

from .rapidapi_views import (
    RapidEndpointDetailView,
    RapidEndpointListCreateView,
    RapidEndpointRotateSecretView,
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
]
