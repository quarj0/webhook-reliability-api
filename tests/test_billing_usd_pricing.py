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
    [("flex", 1, 500, 5951), ("flex", 4, 1250, 14876), ("team", 1, 3500, 41654)],
)
def test_quote_uses_fixed_usd_price_and_rounds_the_order_once(code, bundles, usd_cents, pesewas):
    rate = Decimal("11.901")
    assert quote_settlement(code, ghs_per_usd=rate, bundles=bundles) == SettlementQuote(
        usd_cents, pesewas, rate,
    )


def test_tie_rounds_up_independently_of_decimal_context():
    with localcontext(prec=2):
        quote = quote_settlement("flex", ghs_per_usd=Decimal("12.501"))
    assert quote.amount_minor == 6251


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
    assert len(flex) == 4
    assert all(offer.list_currency == "USD" for offer in (*flex, team))
    assert [offer.bundles for offer in flex] == [1, 4, 10, 40]
    assert [offer.list_amount_minor for offer in flex[:4]] == [500, 1250, 2450, 6200]
    assert [offer.credits_per_purchase for offer in flex] == [25_000, 100_000, 250_000, 1_000_000]
    assert (team.list_amount_minor, team.monthly_event_quota) == (3500, 250_000)


def test_offer_count_respects_the_ledger_ceiling():
    with pytest.raises(ValueError):
        configured_offers(1_000_000_000)


def test_quote_offer_uses_preserved_list_price_and_rejects_stale_or_changed_terms():
    now = datetime(2026, 12, 7, tzinfo=UTC)
    pack = configured_offers()[3]
    observation = RateObservation(Decimal("11.901"), now - timedelta(hours=3))
    quote = quote_offer(pack, observation, now=now)
    assert (quote.list_amount_minor, quote.amount_minor, quote.currency) == (6200, 73786, "GHS")
    with pytest.raises(ValueError, match="offer changed"):
        quote_offer(replace(pack, list_amount_minor=299), observation, now=now)
    for offset in (timedelta(seconds=1), -timedelta(hours=37)):
        with pytest.raises(ValueError, match="stale or in the future"):
            quote_offer(pack, replace(observation, observed_at=now + offset), now=now)
