"""Non-payable Control v2 capacity planning, separate from current checkout."""

from django.urls import path

from .audit_export import AuditExportView
from .capacity_quote_api import (
    CapacityQuoteVerificationView,
    CapacityQuoteView,
    CommercialEntitlementsView,
)
from .pricing_preview_api import PricingPreviewVerificationView, PricingPreviewView

urlpatterns = [
    path(
        "projects/<uuid:project_id>/billing/audit-export/",
        AuditExportView.as_view(),
        name="control-billing-audit-export",
    ),
    path(
        "projects/<uuid:project_id>/billing/pricing-preview/",
        PricingPreviewView.as_view(),
        name="control-billing-pricing-preview",
    ),
    path(
        "projects/<uuid:project_id>/billing/pricing-preview/verify/",
        PricingPreviewVerificationView.as_view(),
        name="control-billing-pricing-preview-verify",
    ),
    path(
        "projects/<uuid:project_id>/billing/capacity-quotes/",
        CapacityQuoteView.as_view(),
        name="control-billing-capacity-quote",
    ),
    path(
        "projects/<uuid:project_id>/billing/capacity-quotes/verify/",
        CapacityQuoteVerificationView.as_view(),
        name="control-billing-capacity-quote-verify",
    ),
    path(
        "projects/<uuid:project_id>/billing/commercial-entitlements/",
        CommercialEntitlementsView.as_view(),
        name="control-billing-commercial-entitlements",
    ),
]
