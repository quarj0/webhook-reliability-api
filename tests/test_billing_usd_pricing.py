from decimal import Decimal, localcontext

import pytest

from apps.billing.usd_pricing import SettlementQuote, quote_settlement


@pytest.mark.parametrize(
    ("code", "bundles", "usd_cents", "pesewas"),
    [("flex", 1, 299, 3558), ("flex", 2, 598, 7117), ("team", 1, 1699, 20220)],
)
def test_quote_uses_fixed_usd_price_and_rounds_the_order_once(code, bundles, usd_cents, pesewas):
    rate = Decimal("11.901")
    assert quote_settlement(code, ghs_per_usd=rate, bundles=bundles) == SettlementQuote(
        usd_cents, pesewas, rate,
    )


def test_tie_rounds_up_independently_of_decimal_context():
    with localcontext(prec=2):
        quote = quote_settlement("flex", ghs_per_usd=Decimal("12.5"))
    assert quote.amount_minor == 3738


@pytest.mark.parametrize("rate", [Decimal("NaN"), Decimal("Infinity"), Decimal("-1"), 11.9])
def test_quote_rejects_invalid_or_float_rates(rate):
    with pytest.raises(ValueError, match="Invalid USD to GHS rate"):
        quote_settlement("team", ghs_per_usd=rate)


@pytest.mark.parametrize(
    ("plan", "bundles"),
    [("free", 1), ("team", 2), ("flex", 21), ("flex", True)],
)
def test_quote_rejects_bad_plan_or_bundle_quantity(plan, bundles):
    with pytest.raises(ValueError):
        quote_settlement(plan, ghs_per_usd=Decimal("12"), bundles=bundles)
