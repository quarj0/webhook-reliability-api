"""API-only routes for the isolated Coolify backend-dev deployment.

The production Django template site on main remains untouched. Next.js/Vinext
is hosted separately on Cloudflare and accesses the control API server-side.
"""

from django.urls import include, path

from apps.billing.catalog_api import public_billing_catalog
from apps.billing.views import paystack_webhook
from apps.ingress.registration import RegisterReferenceView
from apps.ingress.views import IncomingWebhookView

from .health import health, operational_status, readiness

urlpatterns = [
    path("health/", health, name="health"),
    path("ready/", readiness, name="readiness"),
    path("status/", operational_status, name="operational-status"),
    path(
        "api/v1/billing/catalog/", public_billing_catalog, name="public-billing-catalog"
    ),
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
