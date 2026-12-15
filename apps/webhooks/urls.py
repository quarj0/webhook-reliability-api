from django.urls import include, path

from .views import (
    EndpointDetailView,
    EndpointListCreateView,
    EndpointRotateSecretView,
    ProjectDetailView,
    UsageView,
)

urlpatterns = [
    path("", include("apps.ingress.urls")),
    path("project/", ProjectDetailView.as_view(), name="project-detail"),
    path("usage/", UsageView.as_view(), name="usage"),
    path("endpoints/", EndpointListCreateView.as_view(), name="endpoint-list-create"),
    path("endpoints/<uuid:id>/", EndpointDetailView.as_view(), name="endpoint-detail"),
    path(
        "endpoints/<uuid:id>/rotate-secret/",
        EndpointRotateSecretView.as_view(),
        name="endpoint-rotate-secret",
    ),
]
