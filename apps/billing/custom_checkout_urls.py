from django.urls import path

from .custom_checkout_api import (
    CustomCheckoutQuoteView,
    CustomPaidPeriodView,
    CustomPaymentIntentView,
)

urlpatterns = [
    path(
        "projects/<uuid:project_id>/billing/custom/quote/",
        CustomCheckoutQuoteView.as_view(),
        name="control-billing-custom-quote",
    ),
    path(
        "projects/<uuid:project_id>/billing/custom/payment-intent/",
        CustomPaymentIntentView.as_view(),
        name="control-billing-custom-intent",
    ),
    path(
        "projects/<uuid:project_id>/billing/custom/period/",
        CustomPaidPeriodView.as_view(),
        name="control-billing-custom-period",
    ),
]
