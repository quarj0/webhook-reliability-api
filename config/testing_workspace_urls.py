from django.urls import path

from apps.destinations.testing_studio_drafts import TestingStudioDraftView
from apps.ingress.testing_workspace_api import (
    TestingProjectDetailView,
    TestingProjectListView,
    TestingSimulationListView,
)
from apps.ingress.testing_workspace_events import (
    TestingEventSimulationView,
    TestingKeySimulationView,
)
from apps.ingress.testing_workspace_recovery import TestingRecoveryView
from apps.ingress.testing_workspace_resources import (
    TestingResourceCreateView,
    TestingResourceDetailView,
    TestingResourceInventoryView,
    TestingResourceRotateView,
)

urlpatterns = [
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/studio-draft/",
        TestingStudioDraftView.as_view(),
        name="testing-workspace-studio-draft",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/",
        TestingProjectListView.as_view(),
        name="testing-workspace-projects",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/",
        TestingProjectDetailView.as_view(),
        name="testing-workspace-project",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/simulations/",
        TestingSimulationListView.as_view(),
        name="testing-workspace-simulations",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/resources/",
        TestingResourceInventoryView.as_view(),
        name="testing-workspace-resource-inventory",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/resources/<str:kind>/",
        TestingResourceCreateView.as_view(),
        name="testing-workspace-resource-create",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/resources/<str:kind>/<uuid:resource_id>/",
        TestingResourceDetailView.as_view(),
        name="testing-workspace-resource-detail",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/resources/<str:kind>/<uuid:resource_id>/rotate/",
        TestingResourceRotateView.as_view(),
        name="testing-workspace-resource-rotate",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/events/",
        TestingEventSimulationView.as_view(),
        name="testing-workspace-events",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/recovery/<uuid:delivery_id>/",
        TestingRecoveryView.as_view(), name="testing-workspace-recovery",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/key-events/",
        TestingKeySimulationView.as_view(),
        name="testing-workspace-key-events",
    ),
]
