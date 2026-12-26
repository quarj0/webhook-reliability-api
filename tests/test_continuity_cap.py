from fractions import Fraction

import pytest

from apps.billing.continuity_cap import metered_increment_fits


def fits(before, count, cap, other=Fraction(0), plan="team"):
    return metered_increment_fits(
        plan,
        before_units=before,
        requested_units=count,
        cap_cents=cap,
        other_committed_cents=other,
    )


def test_zero_cap_and_included_allowance():
    assert fits(249_999, 1, 0)
    assert not fits(250_000, 1, 0)


def test_exact_cap_not_rounded_per_event():
    assert fits(250_000, 333, 1)
    assert not fits(250_333, 1, 1)
    assert fits(250_000, 1000, 3)
    assert not fits(251_000, 1, 3)


def test_band_boundary_and_existing_commitment():
    assert fits(4_999_999, 1, 14250)
    assert not fits(5_000_000, 1, 14250)
    assert fits(5_000_000, 500, 14252, Fraction(1))
    assert not fits(5_000_000, 501, 14252, Fraction(1))


def test_enterprise_and_already_over_cap():
    assert fits(1_000_000, 0, 0, plan="enterprise")
    assert not fits(1_000_000, 1, 0, plan="enterprise")
    assert not fits(250_000, 0, 0, Fraction(1))


@pytest.mark.parametrize("bad", [-1, True, 1.0, "1", None])
def test_invalid_integer_fields(bad):
    for args in ((bad, 1, 1), (0, bad, 1), (0, 1, bad)):
        with pytest.raises(ValueError):
            fits(*args)


@pytest.mark.parametrize("bad", [Fraction(-1), 1, 1.0, None])
def test_invalid_commitments(bad):
    with pytest.raises(ValueError):
        fits(0, 1, 1, bad)


def test_reject_outside_catalog():
    with pytest.raises(ValueError):
        fits(10_000_000, 1, 1_000_000)
