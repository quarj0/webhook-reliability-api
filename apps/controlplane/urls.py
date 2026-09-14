from django.urls import path

from .views import (
    LoginView,
    LogoutView,
    MeView,
    ProjectAPIKeyListCreateView,
    ProjectAPIKeyRevokeView,
    ProjectDetailView,
    ProjectListCreateView,
    ProjectSubscriptionView,
    ProjectUsageView,
    RegisterView,
)

urlpatterns = [
    path("auth/register/", RegisterView.as_view(), name="control-register"),
    path("auth/login/", LoginView.as_view(), name="control-login"),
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
