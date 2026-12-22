from django.urls import path

from . import views

urlpatterns = [
    path(
        "projects/<uuid:project_id>/portal/config/",
        views.ConfigView.as_view(),
        name="control-portal-config",
    ),
    path(
        "projects/<uuid:project_id>/portal/bindings/",
        views.BindingView.as_view(),
        name="control-portal-bindings",
    ),
    path(
        "projects/<uuid:project_id>/portal/bindings/<uuid:binding_id>/",
        views.BindingDetailView.as_view(),
        name="control-portal-binding",
    ),
    path(
        "projects/<uuid:project_id>/portal-sessions/",
        views.SessionView.as_view(),
        name="control-portal-sessions",
    ),
    path(
        "projects/<uuid:project_id>/portal-sessions/<uuid:session_id>/",
        views.RevokeView.as_view(),
        name="control-portal-revoke",
    ),
    path("portal/session/", views.PortalSessionView.as_view(), name="portal-session"),
    path("portal/destination/", views.DestinationView.as_view(), name="portal-destination"),
    path("portal/subscriptions/", views.SubscriptionsView.as_view(), name="portal-subscriptions"),
    path("portal/test/", views.TestDeliveryView.as_view(), name="portal-test"),
    path("portal/events/", views.EventsView.as_view(), name="portal-events"),
    path("portal/events/<uuid:event_id>/", views.EventView.as_view(), name="portal-event"),
    path("portal/events/<uuid:event_id>/replay/", views.ReplayView.as_view(), name="portal-replay"),
]
