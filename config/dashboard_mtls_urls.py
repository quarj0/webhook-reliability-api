from django.urls import path

from apps.destinations.inbound_mtls_api import (
    InboundMTLSCredentialRevokeView,
    InboundMTLSCredentialsView,
    InboundMTLSReadinessView,
)
from apps.destinations.mtls_api import DestinationMTLSPreparationView

urlpatterns = [
    path(
        "control/v2/projects/<uuid:project_id>/mtls/inbound/",
        InboundMTLSCredentialsView.as_view(),
        name="control-inbound-mtls-credentials",
    ),
    path(
        "control/v2/projects/<uuid:project_id>/mtls/inbound/readiness/",
        InboundMTLSReadinessView.as_view(),
        name="control-inbound-mtls-readiness",
    ),
    path(
        "control/v2/projects/<uuid:project_id>/mtls/inbound/credentials/<uuid:credential_id>/",
        InboundMTLSCredentialRevokeView.as_view(),
        name="control-inbound-mtls-credential-revoke",
    ),
    path(
        "control/v2/projects/<uuid:project_id>/destinations/<uuid:destination_id>/mtls/",
        DestinationMTLSPreparationView.as_view(),
        name="control-destination-mtls-preparation",
    ),
]
