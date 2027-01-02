import json
from fractions import Fraction
from pathlib import Path

import pytest

from apps.billing.continuity_pricing import (
    FLEX_PACKAGES,
    additional_usage_cents,
    candidate_catalog,
    flex_package_cents,
    incremental_usage_cents,
    payload_credit_units,
    planning_quote,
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
        ("team", 5_000_000, 17750),
        ("team", 10_000_000, 27750),
        ("enterprise", 1_000_000, 10000),
        ("custom", 5_000_000, 18000),
        ("custom", 10_000_000, 25500),
        ("enterprise", 10_000_000, 25500),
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
    assert incremental_usage_cents("team", 4_999_999, 5_000_000) == Fraction(3, 1000)
    assert incremental_usage_cents("team", 5_000_000, 5_000_001) == Fraction(1, 500)
    assert incremental_usage_cents("team", 4_999_999, 5_000_001) == Fraction(1, 200)


def test_partition_independent_usage():
    points = [0, 250_000, 250_001, 999_999, 1_000_001, 5_000_000]
    debits = sum(
        incremental_usage_cents("team", a, b)
        for a, b in zip(points, points[1:], strict=False)
    )
    assert debits == additional_usage_cents("team", points[-1])
    assert round_settlement_cents(debits) == 14250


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
        additional_usage_cents("team", 10_000_001)
    with pytest.raises(ValueError):
        additional_usage_cents("enterprise", 10_000_001)
    with pytest.raises(ValueError):
        additional_usage_cents("free", 0)
    with pytest.raises(ValueError):
        incremental_usage_cents("team", 10, 9)
    with pytest.raises(ValueError):
        round_settlement_cents(Fraction(-1))


@pytest.mark.parametrize(
    ("payload_bytes", "units"),
    [
        (0, 1),
        (1, 1),
        (65_535, 1),
        (65_536, 1),
        (65_537, 2),
        (131_072, 2),
        (131_073, 3),
        (196_608, 3),
        (196_609, 4),
        (262_144, 4),
    ],
)
def test_payload_units(payload_bytes, units):
    assert payload_credit_units(payload_bytes) == units


@pytest.mark.parametrize("bad", [-1, True, 1.0, "100", None, 262_145, 10**100])
def test_reject_payload_unit_invalid(bad):
    with pytest.raises(ValueError):
        payload_credit_units(bad)


def test_custom_example_and_selection():
    quote = planning_quote(
        "custom",
        3_000_000,
        workspace_projects=15,
        retention_days=120,
        delivery_capacity_per_second=100,
    )
    assert quote["amount_cents"] == 21_250
    assert [row["amount_cents"] for row in quote["line_items"]] == [
        10000,
        4000,
        1000,
        2250,
        4000,
    ]
    assert quote["payment_available"] is False
    assert quote["commercial_review_required"] is True
    assert planning_quote("custom", 500_000, retention_days=120)["amount_cents"] == 10750


@pytest.mark.parametrize(
    "quote_request",
    [
        {"plan": "free", "event_units": 50_001},
        {"plan": "flex", "event_units": 25_001},
        {"plan": "team", "event_units": 10_000_001},
        {"plan": "custom", "event_units": 10_000_001},
        {"plan": "custom", "event_units": 0, "workspace_projects": 9},
        {"plan": "custom", "event_units": 0, "workspace_projects": 51},
        {"plan": "custom", "event_units": 0, "workspace_projects": True},
        {"plan": "custom", "event_units": 0, "retention_days": -1},
        {"plan": "custom", "event_units": 0, "retention_days": 6},
        {"plan": "custom", "event_units": 0, "retention_days": 7.5},
        {"plan": "custom", "event_units": 0, "retention_days": True},
        {"plan": "custom", "event_units": 0, "retention_days": 91},
        {"plan": "custom", "event_units": 0, "retention_days": 100},
        {"plan": "custom", "event_units": 0, "retention_days": 361},
        {"plan": "custom", "event_units": 0, "retention_days": 390},
        {"plan": "custom", "event_units": 0, "delivery_capacity_per_second": 70},
        {"plan": "custom", "event_units": 0, "delivery_capacity_per_second": 225},
        {"plan": "team", "event_units": 250_000, "retention_days": 90},
        {"plan": "free", "event_units": True},
        {"plan": [], "event_units": 0},
        {"plan": "enterprise", "event_units": 1_000_000},
    ],
)
def test_quote_reject_malformed_or_unsupported(quote_request):
    with pytest.raises(ValueError):
        planning_quote(**quote_request)


@pytest.mark.parametrize("days", range(7, 91))
def test_custom_included_retention_is_whole_days_without_discount_or_addon(days):
    quote = planning_quote("custom", 1_000_000, retention_days=days)
    assert quote["retention_days"] == days
    assert quote["amount_cents"] == 10_000
    assert next(
        row["amount_cents"] for row in quote["line_items"] if row["code"] == "additional_retention"
    ) == 0


@pytest.mark.parametrize("days,extra_cents", [(120, 750), (150, 1500), (360, 6750)])
def test_custom_extended_retention_preserves_exact_steps(days, extra_cents):
    quote = planning_quote("custom", 1_000_000, retention_days=days)
    assert quote["amount_cents"] == 10_000 + extra_cents


def test_candidate_catalog_is_versioned_and_stable():
    original = candidate_catalog()
    changed = candidate_catalog()
    changed["plans"]["free"]["included_units"] = 1
    assert original == candidate_catalog()
    assert original["catalog_version"] == "continuity-draft-7"
    assert original["custom"]["min_retention_days"] == 7
    assert original["plans"]["custom"]["retention_days"] == 90
    assert original["credit_unit_policy"]["policy_id"] == "payload-64kib-v1"
    assert original["credit_unit_policy"]["legacy_policy_id"] == "event-v1"
    for plan in ("flex", "team", "custom"):
        assert original["plans"][plan]["white_label_portal"] is True
    assert original["plans"]["free"]["white_label_portal"] is False


def test_quote_rounding_and_monotonicity():
    previous = 0
    for units in range(1_000_000, 1_001_000):
        q = planning_quote("custom", units, retention_days=120)
        assert q["amount_cents"] >= previous
        assert sum(row["amount_cents"] for row in q["line_items"]) == q["amount_cents"]
        previous = q["amount_cents"]
        expected = (
            Fraction(10_000)
            + additional_usage_cents("custom", units)
            + Fraction(units * 75, 100_000)
        )
        assert q["amount_cents"] == round_settlement_cents(expected)


def test_shared_frontend_parity_fixture_is_exact():
    path = Path(__file__).parent / "fixtures" / "continuity_pricing_v2.json"
    fixture = json.loads(path.read_text())
    assert fixture["catalog"] == candidate_catalog()
    for vector in fixture["vectors"]:
        assert vector["quote"] == planning_quote(**vector["request"])


@pytest.mark.parametrize(
    ("plan", "mtls", "saml", "custom"),
    [
        ("free", False, False, False),
        ("flex", True, False, False),
        ("team", True, True, False),
        ("custom", True, True, True),
    ],
)
def test_candidate_security_and_service_entitlement_packaging(plan, mtls, saml, custom):
    catalog = candidate_catalog()
    row = catalog["plans"][plan]
    assert row["mtls"] is mtls
    assert row["saml_sso"] is saml
    assert row["enterprise_security"] is (mtls and saml)
    assert row["mfa"] is True
    assert row["google_sign_in"] is True
    assert row["custom_sla"] is False
    assert row["priority_support"] is (custom or plan == "team")
    assert catalog["payment_available"] is False
    assert catalog["commercial_review_required"] is True


@pytest.mark.parametrize(
    ("plan", "branding", "included", "addon"),
    [
        ("free", False, 0, False),
        ("flex", True, 0, True),
        ("team", True, 1, False),
        ("custom", True, 1, False),
    ],
)
def test_candidate_paid_portal_branding_and_hostname_packaging(plan, branding, included, addon):
    row = candidate_catalog()["plans"][plan]
    assert row["white_label_portal"] is branding
    assert row["white_label_logo"] is branding
    assert row["custom_portal_hostnames_included"] == included
    assert row["custom_portal_hostname_addon_proposed"] is addon
    assert candidate_catalog()["payment_available"] is False



def test_proposed_flex_hostname_price_is_annual_and_non_payable():
    assert candidate_catalog()["proposed_flex_portal_hostname_addon"] == {
        "annual_cents": 500,
        "hostnames": 1,
        "billing_period": "annual",
        "payment_available": False,
    }


@pytest.mark.parametrize("plan,units,days,cents", [
    ("flex", 25_000, None, 500), ("flex", 100_000, None, 1250),
    ("flex", 250_000, None, 2450), ("flex", 1_000_000, None, 6200),
    ("team", 250_000, None, 3500), ("custom", 1_000_000, 7, 10000),
    ("custom", 1_000_000, 90, 10000),
])
def test_candidate_settlement_keeps_legacy_quotes_separate(plan, units, days, cents):
    from datetime import UTC, datetime, timedelta
    from decimal import Decimal

    from apps.billing.usd_pricing import RateObservation, preview_settlement, quote_settlement

    now = datetime(2026, 12, 1, tzinfo=UTC)
    observation = RateObservation(Decimal("12"), now)
    result = preview_settlement(plan, units, observation, now=now, retention_days=days)
    assert (result.list_amount_minor, result.amount_minor) == (cents, cents * 12)
    assert quote_settlement("team", ghs_per_usd=Decimal("12")).list_amount_minor == 1699
    with pytest.raises(ValueError, match="stale"):
        preview_settlement(plan, units, observation, now=now + timedelta(hours=37))
