"""Legacy public webhook URLs, removable after the Go ownership cutover."""

from django.conf import settings
from django.urls import include, path

from apps.billing.catalog_api import public_billing_catalog
from apps.ingress.registration import RegisterReferenceView
from apps.ingress.views import IncomingWebhookView


def legacy_webhook_urlpatterns():
    if not settings.LEGACY_WEBHOOK_API_ENABLED:
        return []
    return [
        path("api/v1/billing/catalog/", public_billing_catalog, name="public-billing-catalog"),
        path("api/v1/", include("apps.webhooks.urls")),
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
    ]
