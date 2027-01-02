"""Public projection of the currently enforced, built-in offer shapes."""

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from apps.billing.continuity_pricing import FLEX_PACKAGES, TEAM_BASE_CENTS, TEAM_INCLUDED_UNITS
from apps.billing.team_periods import TEAM_DURATION
from apps.billing.views import _plan_catalog, production_quote_scope


def usd_list_catalog(free_quota):
    return {
        "schema_version": 2, "currency": "USD", "settlement_currency": "GHS",
        "free": {"monthly_event_quota": free_quota},
        "team": {
            "amount_minor": TEAM_BASE_CENTS, "monthly_event_quota": TEAM_INCLUDED_UNITS,
            "period_days": TEAM_DURATION.days,
        },
        "flex_packs": [
            {"amount_minor": cents, "credits_per_purchase": units}
            for units, cents in FLEX_PACKAGES
        ],
    }


@never_cache
@require_safe
def public_billing_catalog(request):
    try:
        catalog = _plan_catalog()
        team, flex = catalog["team"], catalog["flex"]
        free_quota = settings.CONTROL_DEFAULT_EVENT_QUOTA
        if (
            type(free_quota) is not int
            or free_quota < 1
            or team["currency"] != "GHS"
            or team["billing_kind"] != "period"
            or team["monthly_event_quota"] is None
            or flex["currency"] != "GHS"
            or flex["billing_kind"] != "credits"
            or flex["monthly_event_quota"] is not None
        ):
            raise ValueError("Unsupported public billing catalog.")
    except (KeyError, ValueError):
        return JsonResponse(
            {"detail": "Pricing is temporarily unavailable."}, status=503
        )
    if production_quote_scope() and request.path.startswith("/control/v2/"):
        return JsonResponse(usd_list_catalog(free_quota))
    return JsonResponse(
        {
            "schema_version": 1,
            "currency": "GHS",
            "free": {"monthly_event_quota": free_quota},
            "team": {
                "amount_minor": team["amount_minor"],
                "monthly_event_quota": team["monthly_event_quota"],
                "period_days": TEAM_DURATION.days,
            },
            "flex": {
                "amount_minor": flex["amount_minor"],
                "credits_per_purchase": flex["credits_per_purchase"],
            },
        }
    )
