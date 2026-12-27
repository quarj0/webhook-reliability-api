from django.urls import path

from .event_plan_api import (
    EventPlanCheckoutQuoteView,
    EventPlanPaymentIntentView,
    EventPlanPurchaseView,
)

urlpatterns = [
    path("projects/<uuid:project_id>/billing/event-plans/quote/",
         EventPlanCheckoutQuoteView.as_view(), name="control-billing-event-plan-quote"),
    path("projects/<uuid:project_id>/billing/event-plans/payment-intent/",
         EventPlanPaymentIntentView.as_view(), name="control-billing-event-plan-intent"),
    path("projects/<uuid:project_id>/billing/event-plans/purchases/<uuid:purchase_id>/",
         EventPlanPurchaseView.as_view(), name="control-billing-event-plan-purchase"),
]
