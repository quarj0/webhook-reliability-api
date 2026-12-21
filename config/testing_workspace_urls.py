from django.urls import path

from apps.ingress.testing_workspace_api import (
    TestingProjectDetailView,
    TestingProjectListView,
    TestingSimulationListView,
)

urlpatterns = [
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/",
        TestingProjectListView.as_view(), name="testing-workspace-projects",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/",
        TestingProjectDetailView.as_view(), name="testing-workspace-project",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/simulations/",
        TestingSimulationListView.as_view(), name="testing-workspace-simulations",
    ),
]
