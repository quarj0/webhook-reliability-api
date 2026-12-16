"""Unwired candidate USD catalog for the billing continuity release.

Not an active checkout catalog. Prices require cost validation before use.
Use integer cents and exact rational rates, never binary floats.
"""

from fractions import Fraction

CATALOG_VERSION = "continuity-draft-1"
FREE_UNITS = 50_000
TEAM_BASE_CENTS = 3_500
TEAM_INCLUDED_UNITS = 250_000
ENTERPRISE_BASE_CENTS = 10_000
ENTERPRISE_INCLUDED_UNITS = 1_000_000
RATE_UNIT = 100_000

# Each pair is (credit units, total USD cents).
FLEX_PACKAGES = (
    (25_000, 500),
    (50_000, 900),
    (100_000, 1_600),
    (250_000, 3_500),
    (500_000, 6_000),
    (1_000_000, 10_000),
    (2_000_000, 17_000),
    (5_000_000, 35_000),
)

# Each pair is (absolute cumulative upper bound, cents per 100k additional units).
TEAM_BANDS = (
    (1_000_000, 300),
    (5_000_000, 250),
    (10_000_000, 200),
    (20_000_000, 150),
    (50_000_000, 100),
)
ENTERPRISE_BANDS = (
    (5_000_000, 150),
    (10_000_000, 120),
    (20_000_000, 90),
    (50_000_000, 65),
    (100_000_000, 45),
    (200_000_000, 35),
    (500_000_000, 25),
)


def _units(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("units must be a nonnegative integer")
    return value


def flex_package_cents(units: int) -> int:
    """Quote only a published candidate package; do not extrapolate."""
    units = _units(units)
    for quantity, cents in FLEX_PACKAGES:
        if quantity == units:
            return cents
    raise ValueError("unsupported Flex package")


def _schedule(plan: str) -> tuple[int, int, tuple[tuple[int, int], ...]]:
    if plan == "team":
        return TEAM_BASE_CENTS, TEAM_INCLUDED_UNITS, TEAM_BANDS
    if plan == "enterprise":
        return ENTERPRISE_BASE_CENTS, ENTERPRISE_INCLUDED_UNITS, ENTERPRISE_BANDS
    raise ValueError("unsupported graduated plan")


def additional_usage_cents(plan: str, total_units: int) -> Fraction:
    """Exact cumulative marginal usage cost in cents, before settlement rounding."""
    total_units = _units(total_units)
    _, included, bands = _schedule(plan)
    if total_units > bands[-1][0]:
        raise ValueError("usage exceeds candidate self-service catalog")
    lower = included
    result = Fraction(0)
    for upper, rate in bands:
        count = max(0, min(total_units, upper) - lower)
        result += Fraction(count * rate, RATE_UNIT)
        if total_units <= upper:
            break
        lower = upper
    return result


def incremental_usage_cents(plan: str, before: int, after: int) -> Fraction:
    """Exact debit delta for an ordered, already-authorized usage increment."""
    before, after = _units(before), _units(after)
    if after < before:
        raise ValueError("usage cannot decrease")
    return additional_usage_cents(plan, after) - additional_usage_cents(plan, before)


def round_settlement_cents(amount: Fraction) -> int:
    """Round nonnegative aggregate USD cents half up, once at settlement.

    Spending-cap admission must check exact accrued debt, not rounded deltas.
    Currency conversion, tax and refund rounding are separate contracts.
    """
    if not isinstance(amount, Fraction) or amount < 0:
        raise ValueError("amount must be a nonnegative Fraction")
    return (2 * amount.numerator + amount.denominator) // (2 * amount.denominator)


def subscription_quote_cents(plan: str, total_units: int) -> int:
    """Illustrative base + usage price; not a payable checkout quotation."""
    base, _, _ = _schedule(plan)
    return base + round_settlement_cents(additional_usage_cents(plan, total_units))
