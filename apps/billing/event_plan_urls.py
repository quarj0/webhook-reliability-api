from django.urls import path

from .catalog_api import public_versioned_billing_catalog
from .event_plan_api import (
    EventPlanCheckoutQuoteView,
    EventPlanPaymentIntentView,
    EventPlanPurchaseView,
)
from .versioned_balance_api import VersionedWorkspaceBalanceView

urlpatterns = [
    path("projects/<uuid:project_id>/billing/versioned-balance/",
         VersionedWorkspaceBalanceView.as_view(), name="control-versioned-workspace-balance"),
    path("billing/catalog/versioned/", public_versioned_billing_catalog,
         name="control-public-versioned-billing-catalog"),
    path("projects/<uuid:project_id>/billing/event-plans/quote/",
         EventPlanCheckoutQuoteView.as_view(), name="control-billing-event-plan-quote"),
    path("projects/<uuid:project_id>/billing/event-plans/payment-intent/",
         EventPlanPaymentIntentView.as_view(), name="control-billing-event-plan-intent"),
    path("projects/<uuid:project_id>/billing/event-plans/purchases/<uuid:purchase_id>/",
         EventPlanPurchaseView.as_view(), name="control-billing-event-plan-purchase"),
]
