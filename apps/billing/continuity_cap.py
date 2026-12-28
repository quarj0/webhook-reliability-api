"""Pure candidate cap arithmetic; callers must reserve atomically in the ledger."""
from fractions import Fraction

from apps.billing.continuity_pricing import additional_usage_cents


def metered_increment_fits(
    plan: str,
    *,
    before_units: int,
    requested_units: int,
    cap_cents: int,
    other_committed_cents: Fraction,
) -> bool:
    """Check exact cumulative usage plus other same-cap commitments.

    Inputs are trusted ledger snapshots, not client-supplied values. The cap
    excludes the base subscription. Other commitments must exclude the usage
    already represented by before_units. A positive decision is not a reservation.
    Consent, currency, tax, period and locking are caller responsibilities.
    """
    for value in (before_units, requested_units, cap_cents):
        if type(value) is not int or value < 0:
            raise ValueError("units and cap must be nonnegative integers")
    if not isinstance(other_committed_cents, Fraction) or other_committed_cents < 0:
        raise ValueError("other commitments must be nonnegative exact cents")
    cost = additional_usage_cents(plan, before_units + requested_units)
    return cost + other_committed_cents <= cap_cents
