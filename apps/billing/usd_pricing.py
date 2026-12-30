"""USD list prices; GHS is the only payment settlement currency."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext

from .continuity_pricing import FLEX_PACKAGES, TEAM_BASE_CENTS, TEAM_INCLUDED_UNITS

# Preserve the wire unit (one 25k bundle) and allow only catalog pack sizes.
FLEX_UNIT = FLEX_PACKAGES[0][0]
FLEX_PRICES = {units // FLEX_UNIT: cents for units, cents in FLEX_PACKAGES}
MAX_USD_BUNDLES = max(FLEX_PRICES)

# Keep the same signed integer ceiling as the payment and grant ledgers.
MAX_GATEWAY_AMOUNT_MINOR = 2_147_483_647


@dataclass(frozen=True)
class SettlementQuote:
    list_amount_minor: int
    amount_minor: int
    ghs_per_usd: Decimal
    list_currency: str = "USD"
    currency: str = "GHS"


def _list_price(plan_code: str, bundles: int) -> int:
    if type(bundles) is not int or not 1 <= bundles <= MAX_USD_BUNDLES:
        raise ValueError("Invalid bundle quantity.")
    if plan_code == "flex" and bundles in FLEX_PRICES:
        return FLEX_PRICES[bundles]
    if plan_code == "team" and bundles == 1:
        return TEAM_BASE_CENTS
    raise ValueError("Unsupported USD-priced checkout.")


def quote_settlement(plan_code: str, *, ghs_per_usd: Decimal, bundles: int = 1) -> SettlementQuote:
    """Round one aggregate USD order to pesewas using a trusted server rate."""
    return convert_usd(_list_price(plan_code, bundles), ghs_per_usd)


def convert_usd(list_amount_minor, ghs_per_usd):
    if type(list_amount_minor) is not int or list_amount_minor <= 0:
        raise ValueError("Invalid list amount.")
    if (
        not isinstance(ghs_per_usd, Decimal) or not ghs_per_usd.is_finite()
        or not Decimal("0.01") <= ghs_per_usd <= Decimal("1000")
        or ghs_per_usd.as_tuple().exponent < -12
    ):
        raise ValueError("Invalid USD to GHS rate.")

    with localcontext(prec=40):
        rounded = (Decimal(list_amount_minor) * ghs_per_usd).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP,
        )
    if not 0 < rounded <= MAX_GATEWAY_AMOUNT_MINOR:
        raise ValueError("Amount outside settlement bounds.")
    return SettlementQuote(list_amount_minor, int(rounded), ghs_per_usd)


@dataclass(frozen=True)
class UsdOffer:
    plan_code: str
    bundles: int
    list_amount_minor: int
    credits_per_purchase: int
    monthly_event_quota: int | None
    list_currency: str = "USD"


def usd_offers(flex_plan: dict, team_plan: dict) -> tuple[UsdOffer, ...]:
    """List all supported bundle sizes without changing existing credit grants."""
    credits = flex_plan.get("credits_per_purchase")
    quota = team_plan.get("monthly_event_quota")
    if (
        flex_plan.get("billing_kind") != "credits"
        or flex_plan.get("monthly_event_quota") is not None
        or type(credits) is not int
        or credits != FLEX_UNIT
        or team_plan.get("billing_kind") != "period"
        or type(quota) is not int
        or quota != TEAM_INCLUDED_UNITS
    ):
        raise ValueError("Invalid Flex or Team entitlements.")
    return (
        *(UsdOffer("flex", count, _list_price("flex", count), credits * count, None)
          for count in FLEX_PRICES),
        UsdOffer("team", 1, _list_price("team", 1), 0, quota),
    )


@dataclass(frozen=True)
class RateObservation:
    """Trusted server observation; never construct it from customer input."""

    ghs_per_usd: Decimal
    observed_at: datetime


def quote_offer(offer: UsdOffer, observation: RateObservation, *, now: datetime) -> SettlementQuote:
    """Reject stale rates before computing the actual GHS checkout amount."""
    if now.utcoffset() is None or observation.observed_at.utcoffset() is None:
        raise ValueError("FX timestamps must include a time zone.")
    age = now - observation.observed_at
    if age < timedelta(0) or age > timedelta(hours=36):
        raise ValueError("FX observation is stale or in the future.")
    if offer.plan_code == "custom":
        return convert_usd(offer.list_amount_minor, observation.ghs_per_usd)
    result = quote_settlement(
        offer.plan_code, ghs_per_usd=observation.ghs_per_usd, bundles=offer.bundles,
    )
    if (
        offer.list_currency != result.list_currency
        or offer.list_amount_minor != result.list_amount_minor
    ):
        raise ValueError("USD offer changed. Refresh before payment.")
    return result
