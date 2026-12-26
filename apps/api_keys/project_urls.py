"""Dedicated resource audience for scoped project keys."""

from django.urls import path

from . import project_views as views

urlpatterns = [
    path("capability/", views.ProjectKeyResourceCapabilityView.as_view(),
         name="project-key-resource-capability"),
    path(
        "<uuid:project_id>/", views.ProjectKeyDetailView.as_view(),
        name="project-key-detail",
    ),
    path(
        "<uuid:project_id>/destinations/",
        views.ProjectKeyDestinationsView.as_view(),
        name="project-key-destinations",
    ),
    path(
        "<uuid:project_id>/destinations/<uuid:destination_id>/",
        views.ProjectKeyDestinationView.as_view(),
        name="project-key-destination",
    ),
    path(
        "<uuid:project_id>/sources/",
        views.ProjectKeySourcesView.as_view(),
        name="project-key-sources",
    ),
    path(
        "<uuid:project_id>/sources/<uuid:source_id>/",
        views.ProjectKeySourceView.as_view(),
        name="project-key-source",
    ),
    path(
        "<uuid:project_id>/sources/<uuid:source_id>/state/",
        views.ProjectKeySourceStateView.as_view(),
        name="project-key-source-state",
    ),
    path(
        "<uuid:project_id>/routes/",
        views.ProjectKeyRoutesView.as_view(),
        name="project-key-routes",
    ),
    path(
        "<uuid:project_id>/routes/<uuid:route_id>/",
        views.ProjectKeyRouteView.as_view(),
        name="project-key-route",
    ),
    path(
        "<uuid:project_id>/bindings/",
        views.ProjectKeyBindingsView.as_view(),
        name="project-key-bindings",
    ),
    path(
        "<uuid:project_id>/bindings/<uuid:binding_id>/",
        views.ProjectKeyBindingView.as_view(),
        name="project-key-binding",
    ),
    path(
        "<uuid:project_id>/alerts/",
        views.ProjectKeyAlertsView.as_view(),
        name="project-key-alerts",
    ),
    path(
        "<uuid:project_id>/source-metrics/",
        views.ProjectKeySourceMetricsView.as_view(), name="project-key-source-metrics",
    ),
    path(
        "<uuid:project_id>/usage/",
        views.ProjectKeyUsageView.as_view(),
        name="project-key-usage",
    ),
]
