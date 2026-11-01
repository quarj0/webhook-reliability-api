
from django.urls import path

from apps.accounts.passwordless_api import EmailCodeStartView, EmailCodeVerifyView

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
    path("me/", MeView.as_view(), name="control-me"),
    path("projects/", ProjectListCreateView.as_view(), name="control-projects"),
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
