"""Public projection of the currently enforced, built-in offer shapes."""

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from apps.billing.team_periods import TEAM_DURATION
from apps.billing.views import _plan_catalog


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


@never_cache
@require_safe
def public_versioned_billing_catalog(request):
    """Canonical approved price shape, separate from per-workspace payment authority.

    A public price is not a GHS payment quote, a reservation, or a promise of
    currently commissioned runtime. Authenticated checkout remains exact and
    independently scoped. Old schema-1 receipts preserve purchased terms.
    """
    from apps.billing.continuity_pricing import candidate_catalog
    from apps.billing.pricing_preview_api import pricing_catalog_revision

    catalog = candidate_catalog()
    return JsonResponse({
        "schema_version": 2,
        "catalog_revision": pricing_catalog_revision(),
        "display_currency": "USD",
        "settlement_currency": "GHS",
        "checkout_authority": "scoped_signed_quote",
        "payment_available": False,
        "catalog": catalog,
        "credit_rollover": {
            "free": "expires_at_calendar_end",
            "flex": "eligible_active_prepaid_packs_only",
            "team": "included_expires_at_period_end",
            "custom": "included_expires_at_period_end",
            "existing_purchases": "preserve_original_terms",
        },
        "credit_accounting": {
            "outbound": "per_accepted_destination",
            "inbound": "per_distinct_verified_notification",
            "manual_replay": "charged_as_new_acceptance",
            "automatic_retry": "no_additional_charge",
            "duplicate": "no_additional_charge",
            "storage_compression": "does_not_change_credit_units",
            "held_for_credits": "charged_only_on_release",
            "hold_hours": 24,
        },
        "pricing_envelope": "in_envelope_scoped_checkout_outside_commercial_review",
    })
