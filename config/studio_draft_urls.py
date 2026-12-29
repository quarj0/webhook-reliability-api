"""New draft-only preferences have canonical v2 paths, never legacy aliases."""

from django.urls import path

from apps.destinations.studio_drafts import StudioDraftView
from apps.destinations.testing_studio_drafts import TestingStudioDraftView

urlpatterns = [
    path(
        "control/v2/projects/<uuid:project_id>/studio-draft/",
        StudioDraftView.as_view(), name="project-studio-draft",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/studio-draft/",
        TestingStudioDraftView.as_view(), name="testing-workspace-studio-draft",
    ),
]
