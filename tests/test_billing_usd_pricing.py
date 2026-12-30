from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext

import pytest

from apps.billing.usd_pricing import (
    RateObservation,
    SettlementQuote,
    quote_offer,
    quote_settlement,
    usd_offers,
)


@pytest.mark.parametrize(
    ("code", "bundles", "usd_cents", "pesewas"),
    [("flex", 1, 299, 3558), ("flex", 2, 599, 7129), ("team", 1, 1699, 20220)],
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


def configured_offers(credits=25_000):
    return usd_offers(
        {"billing_kind": "credits", "credits_per_purchase": credits, "monthly_event_quota": None},
        {"billing_kind": "period", "monthly_event_quota": 250_000},
    )


def test_usd_offers_preserve_flex_quantity_and_team_entitlements():
    *flex, team = configured_offers()
    assert len(flex) == 20
    assert all(offer.list_currency == "USD" for offer in (*flex, team))
    assert [offer.bundles for offer in flex] == list(range(1, 21))
    assert [offer.list_amount_minor for offer in flex[:4]] == [299, 599, 899, 1199]
    assert [offer.list_amount_minor for offer in flex] == [300 * n - 1 for n in range(1, 21)]
    assert [offer.credits_per_purchase for offer in flex] == [25_000 * n for n in range(1, 21)]
    assert (team.list_amount_minor, team.monthly_event_quota) == (1699, 250_000)


def test_offer_count_respects_the_ledger_ceiling():
    *flex, _ = configured_offers(1_000_000_000)
    assert [offer.credits_per_purchase for offer in flex] == [1_000_000_000, 2_000_000_000]


def test_quote_offer_uses_preserved_list_price_and_rejects_stale_or_changed_terms():
    now = datetime(2026, 12, 7, tzinfo=UTC)
    pack = configured_offers()[3]
    observation = RateObservation(Decimal("11.901"), now - timedelta(hours=3))
    quote = quote_offer(pack, observation, now=now)
    assert (quote.list_amount_minor, quote.amount_minor, quote.currency) == (1199, 14269, "GHS")
    with pytest.raises(ValueError, match="offer changed"):
        quote_offer(replace(pack, list_amount_minor=299), observation, now=now)
    for offset in (timedelta(seconds=1), -timedelta(hours=37)):
        with pytest.raises(ValueError, match="stale or in the future"):
            quote_offer(pack, replace(observation, observed_at=now + offset), now=now)
