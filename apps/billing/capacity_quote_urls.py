"""Non-payable Control v2 capacity planning, separate from current checkout."""

from django.urls import path

from .capacity_quote_api import (
    CapacityQuoteVerificationView,
    CapacityQuoteView,
    CommercialEntitlementsView,
)

urlpatterns = [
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
