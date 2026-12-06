"""USD list prices; GHS is the only payment settlement currency."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

from .purchase_terms import FLEX_MAX_BUNDLES_PER_CHECKOUT

FLEX_BUNDLE_USD_CENTS = 299
TEAM_PERIOD_USD_CENTS = 1699

# Keep the same signed integer ceiling as the payment and grant ledgers.
MAX_GATEWAY_AMOUNT_MINOR = 2_147_483_647


@dataclass(frozen=True)
class SettlementQuote:
    list_amount_minor: int
    amount_minor: int
    ghs_per_usd: Decimal
    list_currency: str = "USD"
    currency: str = "GHS"


def quote_settlement(plan_code: str, *, ghs_per_usd: Decimal, bundles: int = 1) -> SettlementQuote:
    """Compute a charge in pesewas, rounding the aggregate USD price only once.

    The caller must supply a fresh, authoritative USD/GHS rate. Never use a
    browser display estimate or accept a rate supplied by the purchaser.
    """
    if type(bundles) is not int or not 1 <= bundles <= FLEX_MAX_BUNDLES_PER_CHECKOUT:
        raise ValueError("Invalid bundle quantity.")
    if plan_code == "flex":
        list_amount_minor = FLEX_BUNDLE_USD_CENTS * bundles
    elif plan_code == "team" and bundles == 1:
        list_amount_minor = TEAM_PERIOD_USD_CENTS
    else:
        raise ValueError("Unsupported USD-priced checkout.")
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
