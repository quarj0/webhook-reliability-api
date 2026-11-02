from django.urls import path

from apps.api_keys.api_views import ProjectAPIKeyDeleteView, ProjectAPIKeyRotateView
from apps.destinations.api_views import (
    DestinationDetailView,
    DestinationListView,
    DestinationRotateSecretView,
)
from apps.events.api_views import (
    ProjectDeliveryStatsView,
    ProjectEventDetailView,
    ProjectEventReplayView,
    ProjectEventsView,
)
from apps.security.mfa_api import MFACompleteView, MFAEnrollmentStartView

from .passwordless_api import EmailCodeStartView, EmailCodeVerifyView
from .views import (
    LogoutView,
    MeView,
    ProjectAPIKeyListCreateView,
    ProjectAPIKeyRevokeView,
    ProjectDetailView,
    ProjectListCreateView,
    ProjectSubscriptionView,
    ProjectUsageView,
)

urlpatterns = [
    path("auth/register/", EmailCodeStartView.as_view(), name="control-register"),
    path("auth/login/", EmailCodeStartView.as_view(), name="control-login"),
    path("auth/email/start/", EmailCodeStartView.as_view(), name="control-email-start"),
    path("auth/email/verify/", EmailCodeVerifyView.as_view(), name="control-email-verify"),
    path("auth/logout/", LogoutView.as_view(), name="control-logout"),
    path("auth/mfa/enroll/", MFAEnrollmentStartView.as_view(), name="control-mfa-enroll"),
    path("auth/mfa/complete/", MFACompleteView.as_view(), name="control-mfa-complete"),
    path("me/", MeView.as_view(), name="control-me"),
    path("projects/", ProjectListCreateView.as_view(), name="control-projects"),
    path("projects/<uuid:project_id>/destinations/", DestinationListView.as_view(),
         name="control-destination-list"),
    path("projects/<uuid:project_id>/destinations/<uuid:destination_id>/",
         DestinationDetailView.as_view(), name="control-destination-detail"),
    path("projects/<uuid:project_id>/destinations/<uuid:destination_id>/rotate-secret/",
         DestinationRotateSecretView.as_view(), name="control-destination-rotate"),
    path("projects/<uuid:project_id>/events/", ProjectEventsView.as_view(),
         name="control-project-events"),
    path("projects/<uuid:project_id>/events/<uuid:event_id>/",
         ProjectEventDetailView.as_view(), name="control-project-event-detail"),
    path("projects/<uuid:project_id>/events/<uuid:event_id>/replay/",
         ProjectEventReplayView.as_view(), name="control-project-event-replay"),
    path("projects/<uuid:project_id>/delivery-stats/", ProjectDeliveryStatsView.as_view(),
         name="control-project-delivery-stats"),
    path(
        "projects/<uuid:project_id>/",
        ProjectDetailView.as_view(),
        name="control-project-detail",
    ),
    path(
        "projects/<uuid:project_id>/usage/",
        ProjectUsageView.as_view(),
        name="control-project-usage",
    ),
    path(
        "projects/<uuid:project_id>/subscription/",
        ProjectSubscriptionView.as_view(),
        name="control-project-subscription",
    ),
    path(
        "projects/<uuid:project_id>/api-keys/<uuid:key_id>/rotate/",
        ProjectAPIKeyRotateView.as_view(),
        name="control-project-api-key-rotate",
    ),
    path(
        "projects/<uuid:project_id>/api-keys/<uuid:key_id>/delete/",
        ProjectAPIKeyDeleteView.as_view(),
        name="control-project-api-key-delete",
    ),
    path(
        "projects/<uuid:project_id>/api-keys/",
        ProjectAPIKeyListCreateView.as_view(),
        name="control-project-api-keys",
    ),
    path(
        "projects/<uuid:project_id>/api-keys/<uuid:key_id>/",
        ProjectAPIKeyRevokeView.as_view(),
        name="control-project-api-key-revoke",
    ),
]
