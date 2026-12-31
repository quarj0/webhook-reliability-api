"""API-only routes for the isolated Coolify backend-dev deployment.

The production Django template site on main remains untouched. Next.js/Vinext
is hosted separately on Cloudflare and accesses the control API server-side.
"""

from django.urls import include, path

from apps.billing.catalog_api import public_billing_catalog
from apps.billing.views import paystack_webhook

from .control_urls import control_urlpatterns
from .health import health, operational_status, readiness
from .legacy_webhook_urls import legacy_webhook_urlpatterns

urlpatterns = [
    path("health/", health, name="health"),
    path("ready/", readiness, name="readiness"),
    path("status/", operational_status, name="operational-status"),
    path(
        "api/v1/billing/catalog/", public_billing_catalog, name="public-billing-catalog"
    ),
    *legacy_webhook_urlpatterns(),
    path("", include("config.testing_workspace_urls")),
    path("", include("config.dashboard_mtls_urls")),
    path("", include("config.dashboard_passkey_urls")),
    path("", include("config.studio_draft_urls")),
    path("", include("config.destination_secret_urls")),
    path("", include("config.dashboard_v3_urls")),
    *control_urlpatterns(),
    path(
        "billing/webhooks/paystack/", paystack_webhook, name="billing-paystack-webhook"
    ),
]
