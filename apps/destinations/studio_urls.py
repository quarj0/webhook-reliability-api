"""Canonical session-authorized Studio routes; do not alias under control v1."""

from django.urls import path

from apps.destinations.go_studio_session import GoStudioSessionView

ROOT = "projects/<uuid:project_id>/destinations/<uuid:destination_id>/go-test/"

urlpatterns = [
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
