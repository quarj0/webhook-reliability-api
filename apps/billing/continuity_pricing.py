"""USD pack prices and capacity planning for the billing continuity release.

Flex packs and Team base are used by USD checkout. Capacity estimates require review.
Use integer cents and exact rational rates, never binary floats.
"""

from fractions import Fraction

CATALOG_VERSION = "continuity-draft-7"
FREE_UNITS = 50_000
TEAM_BASE_CENTS = 3_500
TEAM_INCLUDED_UNITS = 250_000
ENTERPRISE_BASE_CENTS = 10_000
ENTERPRISE_INCLUDED_UNITS = 1_000_000
RATE_UNIT = 100_000
CREDIT_UNIT_POLICY_ID = "payload-64kib-v1"
LEGACY_UNIT_POLICY_ID = "event-v1"
UNIT_BYTES = 65_536
MAX_PAYLOAD_BYTES = 262_144

# Each pair is (credit units, total USD cents).
FLEX_PACKAGES = (
    (25_000, 500),
    (100_000, 1_250),
    (250_000, 2_450),
    (1_000_000, 6_200),
)

# Each pair is (absolute cumulative upper bound, cents per 100k additional units).
TEAM_BANDS = (
    (5_000_000, 300),
    (10_000_000, 200),
)
ENTERPRISE_BANDS = (
    (5_000_000, 200),
    (10_000_000, 150),
)
CUSTOM_PROJECT_CENTS = 200
CUSTOM_RETENTION_CENTS_PER_RATE_UNIT = 75
CUSTOM_THROUGHPUT_CENTS_PER_STEP = 2_000
CUSTOM_RETENTION_STEP_DAYS = 30
CUSTOM_THROUGHPUT_STEP = 25
CUSTOM_INCLUDED_THROUGHPUT = 50

# Advisory calculator limits, not approved resource allocations or throughput SLAs.
CUSTOM_MAX_PROJECTS = 50
CUSTOM_MIN_RETENTION_DAYS = 7
CUSTOM_MAX_RETENTION_DAYS = 360
CUSTOM_MAX_THROUGHPUT = 200
PROPOSED_FLEX_HOSTNAME_ADDON_ANNUAL_CENTS = 500
PLAN_DEFAULTS = (
    ("free", 0, FREE_UNITS, 1, 7),
    ("flex", FLEX_PACKAGES[0][1], FLEX_PACKAGES[0][0], 3, 30),
    ("team", TEAM_BASE_CENTS, TEAM_INCLUDED_UNITS, 10, 90),
    ("custom", ENTERPRISE_BASE_CENTS, ENTERPRISE_INCLUDED_UNITS, 10, 90),
)


def _units(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("units must be a nonnegative integer")
    return value


def payload_credit_units(payload_bytes: int) -> int:
    """Prospective units from accepted, uncompressed payload bytes, not attempts."""
    size = _units(payload_bytes)
    if size > MAX_PAYLOAD_BYTES:
        raise ValueError("above payload maximum")
    return max(1, (size + UNIT_BYTES - 1) // UNIT_BYTES)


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
    if plan in ("custom", "enterprise"):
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


def candidate_catalog() -> dict:
    """Fresh, deterministic JSON-ready draft. Never use for an active checkout."""
    return {
        "catalog_version": CATALOG_VERSION,
        "currency": "USD",
        "payment_available": False,
        "commercial_review_required": True,
        "rate_unit": RATE_UNIT,
        "max_monthly_units": TEAM_BANDS[-1][0],
        "credit_unit_policy": {
            "policy_id": CREDIT_UNIT_POLICY_ID,
            "legacy_policy_id": LEGACY_UNIT_POLICY_ID,
            "unit_bytes": UNIT_BYTES,
            "max_payload_bytes": MAX_PAYLOAD_BYTES,
            "min_units": 1,
            "max_units": MAX_PAYLOAD_BYTES // UNIT_BYTES,
        },
        "plans": {
            name: {
                "base_cents": cents,
                "included_units": units,
                "workspace_projects": projects,
                "retention_days": retention,
                "billing_period": "prepaid_pack" if name == "flex" else "monthly",
                "white_label_portal": name != "free",
                "white_label_logo": name != "free",
                "custom_portal_hostnames_included": 1 if name in ("team", "custom") else 0,
                "custom_portal_hostname_addon_proposed": name == "flex",
                # Keep the legacy bundle indicator for clients migrating to the
                # individual feature keys. The explicit keys are authoritative.
                "enterprise_security": name in ("team", "custom"),
                "mtls": name in ("flex", "team", "custom"),
                "saml_sso": name in ("team", "custom"),
                "mfa": True,
                "google_sign_in": True,
                "custom_sla": False,  # Reserved until measured production SLA approval.
                "priority_support": name in ("team", "custom"),
                "manual_replay": True,
                "auto_replay": name != "free",
                "credit_buffer": True,
                "circuit_protection": True,
            }
            for name, cents, units, projects, retention in PLAN_DEFAULTS
        },
        "proposed_flex_portal_hostname_addon": {
            "annual_cents": PROPOSED_FLEX_HOSTNAME_ADDON_ANNUAL_CENTS,
            "hostnames": 1,
            "billing_period": "annual",
            "payment_available": False,
        },
        "flex_packages": [
            {"event_units": units, "amount_cents": cents}
            for units, cents in FLEX_PACKAGES
        ],
        "team_bands": [
            {"upper_units": upper, "rate_cents": cents}
            for upper, cents in TEAM_BANDS
        ],
        "custom_bands": [
            {"upper_units": upper, "rate_cents": cents}
            for upper, cents in ENTERPRISE_BANDS
        ],
        "custom": {
            "project_addon_cents": CUSTOM_PROJECT_CENTS,
            "retention_addon_cents_per_rate_unit": CUSTOM_RETENTION_CENTS_PER_RATE_UNIT,
            "retention_step_days": CUSTOM_RETENTION_STEP_DAYS,
            "throughput_addon_cents_per_step": CUSTOM_THROUGHPUT_CENTS_PER_STEP,
            "throughput_step": CUSTOM_THROUGHPUT_STEP,
            "included_delivery_capacity_per_second": CUSTOM_INCLUDED_THROUGHPUT,
            "max_workspace_projects": CUSTOM_MAX_PROJECTS,
            "min_retention_days": CUSTOM_MIN_RETENTION_DAYS,
            "max_retention_days": CUSTOM_MAX_RETENTION_DAYS,
            "max_delivery_capacity_per_second": CUSTOM_MAX_THROUGHPUT,
        },
    }


def _custom_step(value, *, minimum, maximum, step):
    value = _units(value)
    if not minimum <= value <= maximum or (value - minimum) % step:
        raise ValueError("configuration requires a supported whole step or commercial quote")
    return value


def _custom_retention(value, included_days):
    value = _units(value)
    if CUSTOM_MIN_RETENTION_DAYS <= value <= included_days:
        return value
    return _custom_step(
        value,
        minimum=included_days,
        maximum=CUSTOM_MAX_RETENTION_DAYS,
        step=CUSTOM_RETENTION_STEP_DAYS,
    )


def planning_quote(
    plan: str,
    event_units: int,
    *,
    workspace_projects: int | None = None,
    retention_days: int | None = None,
    delivery_capacity_per_second: int | None = None,
) -> dict:
    """Authoritative advisory quote with single aggregate rounding.

    Event-unit counts refer to prospective payload credits (not delivery attempts).
    Existing purchased terms and legacy meter remain untouched.
    All limits and rates here are prospective; not a reservation, checkout or SLA.
    """
    if type(plan) is not str:
        raise ValueError("unsupported plan")
    by_name = {row[0]: row[1:] for row in PLAN_DEFAULTS}
    if plan not in by_name:
        raise ValueError("unsupported plan")
    base, included, projects, retention = by_name[plan]
    event_units = _units(event_units)
    if plan != "custom" and any(
        value is not None
        for value in (workspace_projects, retention_days, delivery_capacity_per_second)
    ):
        raise ValueError("configuration add-ons require Custom")

    capacity_units = max(included, event_units)
    line_items = []
    accrued = Fraction(0)

    def add(code, amount):
        nonlocal accrued
        previous = round_settlement_cents(accrued)
        accrued += amount
        # Cumulative rounding keeps displayed components summing to the total.
        line_items.append(
            {"code": code, "amount_cents": round_settlement_cents(accrued) - previous},
        )

    if plan == "free":
        if event_units > included:
            raise ValueError("above Free included allowance")
        add("base", Fraction(base))
    elif plan == "flex":
        capacity_units = event_units
        add("prepaid_credits", Fraction(flex_package_cents(event_units)))
    else:
        add("base", Fraction(base))
        add("additional_event_units", additional_usage_cents(plan, event_units))
    throughput = None
    if plan == "custom":
        projects = _custom_step(
            projects if workspace_projects is None else workspace_projects,
            minimum=projects,
            maximum=CUSTOM_MAX_PROJECTS,
            step=1,
        )
        retention = _custom_retention(
            retention if retention_days is None else retention_days, retention,
        )
        throughput = _custom_step(
            CUSTOM_INCLUDED_THROUGHPUT
            if delivery_capacity_per_second is None
            else delivery_capacity_per_second,
            minimum=CUSTOM_INCLUDED_THROUGHPUT,
            maximum=CUSTOM_MAX_THROUGHPUT,
            step=CUSTOM_THROUGHPUT_STEP,
        )
        base_projects = by_name[plan][2]
        base_retention = by_name[plan][3]
        add("additional_projects", Fraction((projects - base_projects) * CUSTOM_PROJECT_CENTS))
        add(
            "additional_retention",
            Fraction(
                capacity_units
                * (max(0, retention - base_retention) // CUSTOM_RETENTION_STEP_DAYS)
                * CUSTOM_RETENTION_CENTS_PER_RATE_UNIT,
                RATE_UNIT,
            ),
        )
        add(
            "additional_delivery_capacity",
            Fraction(
                ((throughput - CUSTOM_INCLUDED_THROUGHPUT) // CUSTOM_THROUGHPUT_STEP)
                * CUSTOM_THROUGHPUT_CENTS_PER_STEP,
            ),
        )

    return {
        "catalog_version": CATALOG_VERSION,
        "plan": plan,
        "credit_unit_policy_id": CREDIT_UNIT_POLICY_ID,
        "currency": "USD",
        "billing_period": "prepaid_pack" if plan == "flex" else "monthly",
        "event_units": event_units,
        "capacity_units": capacity_units,
        "workspace_projects": projects,
        "retention_days": retention,
        "delivery_capacity_per_second": throughput,
        "line_items": line_items,
        "amount_cents": round_settlement_cents(accrued),
        "payment_available": False,
        "commercial_review_required": True,
    }
