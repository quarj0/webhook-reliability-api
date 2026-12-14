from django.urls import path

from .registration import RegistrationKeyListCreateView, RegistrationKeyRevokeView
from .views import (
    BindingDetailView,
    BindingListCreateView,
    EndpointDeliveryContractView,
    RouteDetailView,
    RouteListCreateView,
    SourceDetailView,
    SourceListCreateView,
    SourceRotateSecretView,
)

urlpatterns = [
    path(
        "destinations/<uuid:id>/delivery/",
        EndpointDeliveryContractView.as_view(),
        name="destination-delivery-contract",
    ),
    path(
        "reference-registration-keys/",
        RegistrationKeyListCreateView.as_view(),
        name="ingress-reference-registration-keys",
    ),
    path(
        "reference-registration-keys/<uuid:id>/revoke/",
        RegistrationKeyRevokeView.as_view(),
        name="ingress-reference-registration-key-revoke",
    ),
    path("sources/", SourceListCreateView.as_view(), name="ingress-sources"),
    path(
        "sources/<uuid:id>/", SourceDetailView.as_view(), name="ingress-source-detail"
    ),
    path(
        "sources/<uuid:id>/rotate-secret/",
        SourceRotateSecretView.as_view(),
        name="ingress-source-rotate",
    ),
    path("routes/", RouteListCreateView.as_view(), name="ingress-routes"),
    path("routes/<uuid:id>/", RouteDetailView.as_view(), name="ingress-route-detail"),
    path(
        "reference-bindings/", BindingListCreateView.as_view(), name="ingress-bindings"
    ),
    path(
        "reference-bindings/<uuid:id>/",
        BindingDetailView.as_view(),
        name="ingress-binding-detail",
    ),
]
