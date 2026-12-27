"""Versioned commercial quote review and consent only; no checkout route."""

from django.urls import path

from .commercial_offer_api import (
    CommercialQuoteConsentView,
    CommercialQuoteDetailView,
    IssueCommercialQuoteView,
)

urlpatterns = [
    path(
        "projects/<uuid:project_id>/billing/commercial-offers/<slug:plan_code>/quote/",
        IssueCommercialQuoteView.as_view(),
        name="control-billing-commercial-offer-quote",
    ),
    path(
        "projects/<uuid:project_id>/billing/commercial-quotes/<uuid:quote_id>/",
        CommercialQuoteDetailView.as_view(),
        name="control-billing-commercial-quote",
    ),
    path(
        "projects/<uuid:project_id>/billing/commercial-quotes/<uuid:quote_id>/consent/",
        CommercialQuoteConsentView.as_view(),
        name="control-billing-commercial-quote-consent",
    ),
]
