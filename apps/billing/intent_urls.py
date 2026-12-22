"""New billing routes belong to the Control v2 audience only."""

from django.urls import path

from .payment_intents_api import BillingPaymentIntentDetailView, BillingPaymentIntentView

urlpatterns = [
    path(
        "projects/<uuid:project_id>/billing/payment-intents/",
        BillingPaymentIntentView.as_view(),
        name="control-billing-payment-intent",
    ),
    path(
        "projects/<uuid:project_id>/billing/payment-intents/<uuid:intent_id>/",
        BillingPaymentIntentDetailView.as_view(),
        name="control-billing-payment-intent-detail",
    ),
]
