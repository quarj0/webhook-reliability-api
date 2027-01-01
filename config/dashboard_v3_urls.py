"""New private dashboard contracts are canonical v2 only."""

from django.urls import path

from apps.billing.control_api import WorkspaceDowngradeView
from apps.destinations.dispatch_rate import DestinationRateView
from apps.destinations.observability import DestinationObservabilityView
from apps.events.advanced_analytics import ProjectAdvancedAnalyticsView
from apps.events.history_revision import ProjectDeliveryHistoryRevisionView
from apps.events.throughput import ProjectDeliveryThroughputView
from apps.ingress.route_lifecycle import (
    IncomingRouteLifecycleCollectionView,
    IncomingRouteLifecycleDetailView,
)
from apps.ingress.source_lifecycle import IncomingSourceLifecycleView
from apps.projects.dashboard_allowance import ProjectAllowanceView

urlpatterns = [
    path(
        "control/v2/projects/<uuid:project_id>/destinations/<uuid:destination_id>/rate-limit/",
        DestinationRateView.as_view(), name="control-destination-rate-limit",
    ),
    path("control/v2/projects/<uuid:project_id>/incoming/sources/<uuid:source_id>/lifecycle/",
         IncomingSourceLifecycleView.as_view(), name="control-source-lifecycle"),
    path("control/v2/projects/<uuid:project_id>/incoming/route-lifecycle/<uuid:route_id>/",
         IncomingRouteLifecycleDetailView.as_view(), name="control-route-lifecycle-detail"),
    path(
        "control/v2/projects/<uuid:project_id>/billing/workspace-downgrade/",
        WorkspaceDowngradeView.as_view(),
        name="control-workspace-downgrade",
    ),
    path(
        "control/v2/projects/<uuid:project_id>/incoming/route-lifecycle/",
        IncomingRouteLifecycleCollectionView.as_view(),
        name="control-incoming-route-lifecycle",
    ),
    path(
        "control/v2/projects/<uuid:project_id>/delivery-throughput/",
        ProjectDeliveryThroughputView.as_view(),
        name="control-project-delivery-throughput",
    ),
    path(
        "control/v2/projects/<uuid:project_id>/events/revision/",
        ProjectDeliveryHistoryRevisionView.as_view(),
        name="control-project-delivery-history-revision",
    ),
    path(
        "control/v2/projects/<uuid:project_id>/destinations/observability/",
        DestinationObservabilityView.as_view(),
        name="control-destination-observability",
    ),
    path(
        "control/v2/projects/<uuid:project_id>/advanced-analytics/",
        ProjectAdvancedAnalyticsView.as_view(),
        name="control-v2-project-advanced-analytics",
    ),
    path(
        "control/v2/projects/<uuid:project_id>/allowance/",
        ProjectAllowanceView.as_view(),
        name="control-project-allowance",
    ),
]
