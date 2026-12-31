from django.urls import path

from .portal import PortalAdmin, PortalCustomer

urlpatterns = [
    path(
        "projects/<uuid:project_id>/portal-sessions/",
        PortalAdmin.as_view(),
        name="control-portal-sessions",
    ),
    path("customer-portal/", PortalCustomer.as_view(), name="customer-portal"),
]
