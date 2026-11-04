"""API-only URL configuration shared by production and isolated development.

Production uses HOOKSTRIDE_API_ONLY=1 with its existing production database.
Development uses HOOKSTRIDE_API_DEV=1 with its isolated Compose database.
Neither configuration exposes the Django-template website or dashboard.
"""

from django.urls import include, path

from apps.billing.views import paystack_webhook
from apps.ingress.registration import RegisterReferenceView
from apps.ingress.views import IncomingWebhookView

from .health import health, operational_status, readiness

urlpatterns = [
    path("health/", health, name="health"),
    path("ready/", readiness, name="readiness"),
    path("status/", operational_status, name="operational-status"),
    path("api/v1/", include("apps.webhooks.urls")),
    path("control/v1/", include("apps.controlplane.urls")),
    path(
        "ingest/v1/<uuid:source_id>/",
        IncomingWebhookView.as_view(),
        name="webhook-ingest",
    ),
    path(
        "ingest/v1/register-reference/",
        RegisterReferenceView.as_view(),
        name="reference-register",
    ),
    path(
        "billing/webhooks/paystack/", paystack_webhook, name="billing-paystack-webhook"
    ),
    path("rapidapi/v1/", include("apps.controlplane.rapidapi_urls")),
]
