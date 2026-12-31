"""New draft-only preferences have canonical v2 paths, never legacy aliases."""

from django.urls import path

from apps.destinations.go_studio_session import GoStudioSessionView
from apps.destinations.studio_drafts import StudioDraftView
from apps.destinations.testing_studio_drafts import TestingStudioDraftView

ROOT = "control/v2/projects/<uuid:project_id>/destinations/<uuid:destination_id>/go-test/"

urlpatterns = [
    path(ROOT + "session/", GoStudioSessionView.as_view(quick=True),
         name="control-destination-go-quick-test-session"),
    path(ROOT + "studio/session/", GoStudioSessionView.as_view(),
         name="control-destination-go-test-studio-session"),
    path(
        "control/v2/projects/<uuid:project_id>/studio-draft/",
        StudioDraftView.as_view(), name="project-studio-draft",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/studio-draft/",
        TestingStudioDraftView.as_view(), name="testing-workspace-studio-draft",
    ),
]
