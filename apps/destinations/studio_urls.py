"""Canonical session-authorized Studio routes; do not alias under control v1."""

from django.urls import path

from apps.destinations.go_studio_session import GoStudioSessionView
from apps.destinations.studio_drafts import StudioDraftView

ROOT = "projects/<uuid:project_id>/destinations/<uuid:destination_id>/go-test/"

urlpatterns = [
    path(
        "projects/<uuid:project_id>/studio-draft/",
        StudioDraftView.as_view(),
        name="control-project-studio-draft",
    ),
    path(
        ROOT + "session/",
        GoStudioSessionView.as_view(quick=True),
        name="control-destination-go-quick-test-session",
    ),
    path(
        ROOT + "studio/session/",
        GoStudioSessionView.as_view(),
        name="control-destination-go-test-studio-session",
    ),
]
