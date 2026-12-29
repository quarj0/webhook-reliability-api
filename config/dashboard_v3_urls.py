"""New private dashboard contracts are canonical v2 only."""
from django.urls import path

from apps.events.advanced_analytics import ProjectAdvancedAnalyticsView
from apps.projects.dashboard_allowance import ProjectAllowanceView

urlpatterns = [
    path("control/v2/projects/<uuid:project_id>/advanced-analytics/",
         ProjectAdvancedAnalyticsView.as_view(), name="control-v2-project-advanced-analytics"),
    path("control/v2/projects/<uuid:project_id>/allowance/",
         ProjectAllowanceView.as_view(), name="control-project-allowance"),
]
