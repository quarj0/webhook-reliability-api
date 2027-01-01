"""Offline USD scenario comparison. No checkout, grants, database, or network."""

import argparse
import json
from fractions import Fraction
from math import ceil

from apps.billing.continuity_pricing import (
    CATALOG_VERSION,
    CUSTOM_MAX_THROUGHPUT,
    payload_credit_units,
    round_settlement_cents,
    subscription_quote_cents,
)

VERSION = "volume-analysis-v1"
COMMITMENT = 10_000_000
PERIOD_SECONDS = 30 * 86400
# Internal sensitivity curve only. Upper bound inclusive, USD cents per million
# additional credits. Repricing the entire volume at the last rate creates cliffs.
BANDS = ((25_000_000, 1400), (50_000_000, 1200),
         (100_000_000, 1000), (1_000_000_000, 800))


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Expected an integer in [{low}, {high}]")
    return value


def marginal_model(credits):
    _integer(credits, COMMITMENT, 10**15)
    if credits > BANDS[-1][0]:
        return None
    lower = COMMITMENT
    exact = Fraction(subscription_quote_cents("custom", lower))
    for upper, rate in BANDS:
        exact += Fraction((min(upper, credits) - lower) * rate, 1_000_000)
        if credits <= upper:
            break
        lower = upper
    return round_settlement_cents(exact)


def assess(*, events, payload_bytes, fanout, attempts_milli, peak_factor, retention_days,
           cost_cents, fee_bps, margin_bps, deployment):
    """One homogeneous workload. Supply all-in monthly cost excluding percentage fees."""
    _integer(events, 1, 10**12)
    _integer(fanout, 1, 250)
    _integer(attempts_milli, 1000, 100_000)
    _integer(peak_factor, 1, 10_000)
    _integer(retention_days, 7, 360)
    _integer(cost_cents, 1, 10**12)
    _integer(fee_bps, 0, 9999)
    _integer(margin_bps, 0, 9999)
    if fee_bps + margin_bps >= 10000 or deployment not in ("shared", "dedicated"):
        raise ValueError("Invalid cost model")
    deliveries = events * fanout
    credits = deliveries * payload_credit_units(payload_bytes)
    candidate = marginal_model(credits)
    attempts = Fraction(deliveries * attempts_milli, 1000)
    peak = ceil(attempts * peak_factor / PERIOD_SECONDS)
    floor = ceil(Fraction(cost_cents * 10000, 10000 - fee_bps - margin_bps))
    return {
        "version": VERSION, "base_catalog": CATALOG_VERSION,
        "currency": "USD", "deployment": deployment, "period_days": 30,
        "deliveries": deliveries, "credits": credits, "attempts": ceil(attempts),
        "retention_days": retention_days,
        "retained_payload_bytes": ceil(Fraction(deliveries * payload_bytes * retention_days, 30)),
        "peak_attempts_per_second": peak,
        "above_advisory_capacity": peak > CUSTOM_MAX_THROUGHPUT,
        "volume_only_cents": candidate,
        "cost_floor_cents": floor,
        "shortfall_cents": None if candidate is None else max(0, floor - candidate),
        "above_modeled_range": candidate is None,
        "commercial_review_required": True, "payment_available": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("events", "payload-bytes", "fanout", "attempts-milli", "peak-factor",
                  "retention-days", "cost-cents", "fee-bps", "margin-bps"):
        parser.add_argument("--" + field, required=True, type=int)
    parser.add_argument("--deployment", choices=["shared", "dedicated"], required=True)
    try:
        print(json.dumps(assess(**vars(parser.parse_args())), indent=2))
    except ValueError as exc:
        parser.error(str(exc))
