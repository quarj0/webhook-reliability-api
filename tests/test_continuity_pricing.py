from fractions import Fraction

import pytest

from apps.billing.continuity_pricing import (
    FLEX_PACKAGES,
    additional_usage_cents,
    flex_package_cents,
    incremental_usage_cents,
    round_settlement_cents,
    subscription_quote_cents,
)


@pytest.mark.parametrize(
    ("plan", "units", "expected"),
    [
        ("team", 0, 3500),
        ("team", 250_000, 3500),
        ("team", 500_000, 4250),
        ("team", 1_000_000, 5750),
        ("team", 5_000_000, 15750),
        ("team", 50_000_000, 70750),
        ("enterprise", 1_000_000, 10000),
        ("enterprise", 5_000_000, 16000),
        ("enterprise", 10_000_000, 22000),
        ("enterprise", 500_000_000, 183000),
    ],
)
def test_candidate_subscription_prices(plan, units, expected):
    assert subscription_quote_cents(plan, units) == expected


def test_flex_packages_discount_with_volume():
    previous = None
    for units, cents in FLEX_PACKAGES:
        assert flex_package_cents(units) == cents
        unit_cost = Fraction(cents, units)
        if previous is not None:
            assert unit_cost < previous
        previous = unit_cost


def test_marginal_rate_changes_only_after_boundary():
    assert incremental_usage_cents("team", 999_999, 1_000_000) == Fraction(3, 1000)
    assert incremental_usage_cents("team", 1_000_000, 1_000_001) == Fraction(1, 400)
    assert incremental_usage_cents("team", 999_999, 1_000_001) == Fraction(11, 2000)


def test_partition_independent_usage():
    points = [0, 250_000, 250_001, 999_999, 1_000_001, 5_000_000]
    debits = sum(
        incremental_usage_cents("team", a, b)
        for a, b in zip(points, points[1:], strict=False)
    )
    assert debits == additional_usage_cents("team", points[-1])
    assert round_settlement_cents(debits) == 12250


def test_round_once():
    assert round_settlement_cents(Fraction(49, 100)) == 0
    assert round_settlement_cents(Fraction(1, 2)) == 1
    assert round_settlement_cents(Fraction(3, 2)) == 2
    assert round_settlement_cents(Fraction(0)) == 0


@pytest.mark.parametrize("units", [-1, True, 1.0, "25000", None])
def test_reject_invalid_units(units):
    with pytest.raises(ValueError):
        flex_package_cents(units)
    with pytest.raises(ValueError):
        additional_usage_cents("team", units)


def test_reject_unsupported_quotes():
    with pytest.raises(ValueError):
        flex_package_cents(25_001)
    with pytest.raises(ValueError):
        additional_usage_cents("team", 50_000_001)
    with pytest.raises(ValueError):
        additional_usage_cents("enterprise", 500_000_001)
    with pytest.raises(ValueError):
        additional_usage_cents("free", 0)
    with pytest.raises(ValueError):
        incremental_usage_cents("team", 10, 9)
    with pytest.raises(ValueError):
        round_settlement_cents(Fraction(-1))
