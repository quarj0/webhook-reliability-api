"""API-only routes for the isolated Coolify backend-dev deployment.

The production Django template site on main remains untouched. Next.js/Vinext
is hosted separately on Cloudflare and accesses the control API server-side.
"""

from django.urls import path

from apps.billing.catalog_api import public_billing_catalog
from apps.billing.views import paystack_webhook
from apps.ingress.testing_workspace_api import (
    TestingProjectDetailView,
    TestingProjectListView,
    TestingSimulationListView,
)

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
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/",
        TestingProjectListView.as_view(), name="testing-workspace-projects",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/",
        TestingProjectDetailView.as_view(), name="testing-workspace-project",
    ),
    path(
        "control/v2/testing/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/simulations/",
        TestingSimulationListView.as_view(), name="testing-workspace-simulations",
    ),
    *control_urlpatterns(),
    path(
        "billing/webhooks/paystack/", paystack_webhook, name="billing-paystack-webhook"
    ),
]
