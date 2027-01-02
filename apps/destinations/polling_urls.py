"""Canonical polling control routes are never included under the v1 namespace."""

from django.urls import path

from apps.destinations.polling_control_api import (
    PollingConsumerDetailView,
    PollingConsumerListView,
    PollingCredentialListView,
    PollingCredentialRevokeView,
    PollingCredentialRotateView,
)

ROOT = "projects/<uuid:project_id>/destinations/<uuid:destination_id>/polling/consumers/"

urlpatterns = [
    path(ROOT, PollingConsumerListView.as_view(), name="control-polling-consumers"),
    path(
        ROOT + "<uuid:consumer_id>/",
        PollingConsumerDetailView.as_view(),
        name="control-polling-consumer",
    ),
    path(
        ROOT + "<uuid:consumer_id>/credentials/",
        PollingCredentialListView.as_view(),
        name="control-polling-credentials",
    ),
    path(
        ROOT + "<uuid:consumer_id>/credentials/<uuid:credential_id>/rotate/",
        PollingCredentialRotateView.as_view(),
        name="control-polling-credential-rotate",
    ),
    path(
        ROOT + "<uuid:consumer_id>/credentials/<uuid:credential_id>/revoke/",
        PollingCredentialRevokeView.as_view(),
        name="control-polling-credential-revoke",
    ),
]
