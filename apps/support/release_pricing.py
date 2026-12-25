"""Read-only answers for the agreed release plan schedule.

Keep these facts aligned with continuity-draft-7. No payment, entitlement,
currency conversion, spending-cap, or renewal mutation is performed here.
An existing purchase retains its recorded terms.
"""

import json
import re
from fractions import Fraction
from pathlib import Path

# Exact read-only continuity-draft-7 fixture from #893, commit 78f2729749243d06.
# The billing implementation is reviewed separately; when composed, the test
# enforces parity with the canonical fixture. No active entitlement or checkout.
_FIXTURE = json.loads(Path(__file__).with_name("release_catalog.json").read_text(encoding="utf-8"))
_CATALOG = _FIXTURE["catalog"]
PLANS = _CATALOG["plans"]
FREE = PLANS["free"]["included_units"]
FLEX = {item["event_units"]: item["amount_cents"] for item in _CATALOG["flex_packages"]}
MAX_SELF_SERVICE = _CATALOG["max_monthly_units"]
RATE_UNIT = _CATALOG["rate_unit"]

_PRICE = re.compile(
    r"\b(?:price[sd]?|pricing|cost[sd]?|how much|charge[sd]?|quote|pay|what are the plans)\b"
)
_EXCLUDED = re.compile(
    r"\b(?:overage|automatic(?:ally)?|retries?|retrying|fail(?:ed|ure|s)?|"
    r"refunds?|disputes?|chargeback|idempotent|metering|payload|ki[b]?|"
    r"per event|per request|already paid|payment reference|receipt)\b"
)
_PLAN = re.compile(r"\b(free|flex|team|custom|enterprise)\b")
_CREDIT_VOLUME = re.compile(
    r"(?<![\d.,])([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,9}(?:\.[0-9]{1,3})?)"
    r"\s*(million|thousand|[mk])?\s*(credits?|events?)\b"
)
_SHORT_PLAN = re.compile(
    r"(?:(?:and|what about|how about|for|with)\s+)?(?:the\s+)?"
    r"(free|flex|team|custom|enterprise)(?:\s+plan)?[?.! ]*"
)
_CHECKOUT = (
    "\n\nThese are USD plan estimates, not a checkout "
    "or a charge. No fixed exchange rate is promised. Actual offers, taxes, currency, "
    "renewal and the applicable "
    "purchase terms are confirmed in authenticated workspace billing. "
    "Existing purchases keep their recorded terms. "
    "[Pricing](https://hookstride.com/pricing)."
)


def _currency(cents):
    return f"${cents // 100:,}.{cents % 100:02d}"


def _rounded(exact):
    return (2 * exact.numerator + exact.denominator) // (2 * exact.denominator)


def quote_cents(plan, units, *, projects=None, retention=None, throughput=None):
    if not 0 <= units <= MAX_SELF_SERVICE:
        raise ValueError("outside supported quote volume")
    terms = PLANS[plan]
    if plan == "free":
        if units > FREE:
            raise ValueError("above Free allowance")
        return 0
    if plan == "flex":
        if units not in FLEX:
            raise ValueError("no exact Flex pack")
        return FLEX[units]
    included = terms["included_units"]
    exact = Fraction(terms["base_cents"])
    lower = included
    for band in _CATALOG[f"{plan}_bands"]:
        upper = band["upper_units"]
        exact += Fraction(max(0, min(units, upper) - lower) * band["rate_cents"], RATE_UNIT)
        lower = upper
    if plan == "custom":
        rules = _CATALOG["custom"]
        default_projects = terms["workspace_projects"]
        default_retention = terms["retention_days"]
        default_throughput = rules["included_delivery_capacity_per_second"]
        projects = default_projects if projects is None else projects
        retention = default_retention if retention is None else retention
        throughput = default_throughput if throughput is None else throughput
        if not default_projects <= projects <= rules["max_workspace_projects"]:
            raise ValueError("unsupported project count")
        if not rules["min_retention_days"] <= retention <= rules["max_retention_days"]:
            raise ValueError("unsupported retention")
        additional_days = max(0, retention - default_retention)
        if additional_days % rules["retention_step_days"]:
            raise ValueError("retention requires whole steps")
        extra_rate = throughput - default_throughput
        if not 0 <= extra_rate <= rules["max_delivery_capacity_per_second"] - default_throughput:
            raise ValueError("unsupported capacity")
        if extra_rate % rules["throughput_step"]:
            raise ValueError("capacity requires whole steps")
        exact += (projects - default_projects) * rules["project_addon_cents"]
        exact += Fraction(
            max(units, included) * (additional_days // rules["retention_step_days"])
            * rules["retention_addon_cents_per_rate_unit"], RATE_UNIT,
        )
        exact += (extra_rate // rules["throughput_step"]) * rules["throughput_addon_cents_per_step"]
    return _rounded(exact)


def _schedule():
    free, flex, team, custom = (PLANS[name] for name in ("free", "flex", "team", "custom"))
    packs = ", ".join(f"{units:,}/{_currency(cents)}" for units, cents in FLEX.items())
    parts = [
        f"- **Free:** $0/month, {free['included_units']:,} credits; "
        f"{free['retention_days']}-day retention.",
        f"- **Flex:** prepaid packs {packs}; {flex['retention_days']}-day retention. "
        "Unused active credits carry forward.",
        f"- **Team:** {_currency(team['base_cents'])}/30 days includes "
        f"{team['included_units']:,} credits and {team['retention_days']}-day retention.",
        f"- **Custom:** from {_currency(custom['base_cents'])}/month includes "
        f"{custom['included_units']:,} credits. Configure projects, retention and "
        "shared delivery capacity.",
    ]
    for plan in ("team", "custom"):
        bands = _CATALOG[f"{plan}_bands"]
        prices = " then ".join(
            f"{_currency(band['rate_cents'])} per 100,000 up to {band['upper_units']:,}"
            for band in bands
        )
        parts.append(f"- **{plan.title()} additional capacity:** {prices} credits total.")
    return (
        "\n".join(parts) + f"\nAbove {MAX_SELF_SERVICE:,} credits, contact support. "
        "No surprise postpaid overages."
    )


def _quantity(value):
    matches = list(_CREDIT_VOLUME.finditer(value))
    if len(matches) != 1:
        return None
    number, suffix, unit = matches[0].groups()
    factor = {"million": 1_000_000, "m": 1_000_000, "thousand": 1000, "k": 1000,
              None: 1}[suffix]
    amount = Fraction(number.replace(",", "")) * factor
    if amount.denominator != 1 or amount <= 0:
        return None
    return int(amount), unit.startswith("event")


def _custom_config(text):
    result = {}
    for key, pattern in (
        ("projects", r"\b([0-9]{1,3})\s+projects?\b"),
        ("retention", r"\b([0-9]{1,3})\s*[- ]?days?\s*(?:of\s+)?retention\b"),
        ("throughput", r"\b([0-9]{1,4})\s+deliveries\s*(?:/s|per second)\b"),
    ):
        match = re.search(pattern, text)
        if match:
            result[key] = int(match[1])
    return result


def _plan_names(value):
    return {"custom" if item == "enterprise" else item for item in _PLAN.findall(value)}


def _pricing_question(text):
    # Price comparisons must take precedence over generic usage-policy answers,
    # but refund, metering, exhausted-credit and charge disputes are separate.
    personal = re.search(
        r"\b(?:my (?:current )?(?:bill|plan|payment|subscription|balance)|"
        r"actual charge|already charged)\b", text,
    )
    plan_terms = _PLAN.search(text) and re.search(
        r"\b(?:how many|what|included)\b.{0,45}\b(?:credits?|allowance|plans?)\b", text,
    )
    all_plans = bool(re.search(r"\b(?:all (?:your |the )?plans|what are the plans)\b", text))
    return bool((_PRICE.search(text) or plan_terms or all_plans)
                and (all_plans or not _EXCLUDED.search(text)) and not personal)


def release_price_answer(question, previous_user_question=""):
    text = question.casefold().strip()
    prior = previous_user_question.casefold().strip()
    plans = _plan_names(text)
    quantity = _quantity(text)
    if _pricing_question(text):
        if not quantity and re.search(r"\b(?:ghs|cedis|eur|euros)\b", text):
            quantity = _quantity(prior) if _pricing_question(prior) else None
            if not plans:
                plans = _plan_names(prior) if _pricing_question(prior) else set()
    elif _pricing_question(prior) and _SHORT_PLAN.fullmatch(text):
        quantity = _quantity(prior)
    elif _pricing_question(prior) and re.fullmatch(
        r"(?:and |but )?(?:does|do|will) (?:it|they|credits|the credits) expire[?.! ]*", text,
    ):
        return (
            "Flex credits are prepaid; unused active credits carry forward under their "
            "recorded purchase terms. Free resets monthly. Team and Custom are paid "
            "period allowances; event retention is separate from credit expiry."
            + _CHECKOUT
        )
    elif _pricing_question(prior) and re.fullmatch(
        r"(?:and |what about |how about |for )(?:a|one) million[?.! ]*", text,
    ):
        quantity = (1_000_000, False)
    elif _pricing_question(prior) and quantity and re.match(
        r"^(?:and|what about|how about|for|with)\b", text,
    ):
        pass
    else:
        return None
    if not plans:
        plans = {"free", "flex", "team", "custom"}
    if not quantity:
        # Avoid guessing a quantity from a malformed/compound numeric request.
        if _CREDIT_VOLUME.search(text):
            return "Which single credit quantity would you like me to estimate?" + _CHECKOUT
        return _schedule() + _CHECKOUT
    units, is_events = quantity
    if is_events:
        return (
            "How many credits will those events use? Under payload-credit terms, "
            "each started 64 KiB of uncompressed payload consumes one credit. "
            "Outbound fan-out meters each destination. I can estimate a price "
            "if you give me the monthly credit quantity, or estimate using "
            "one credit per event if that assumption fits."
        ) + _CHECKOUT
    lines = [f"For **{units:,} credits**, the USD plan estimates are:"]
    if "free" in plans:
        lines.append("**Free:** $0 within the 50,000 monthly allowance."
                     if units <= FREE else "**Free:** 50,000/month; this exceeds the allowance.")
    if "flex" in plans:
        lines.append(f"**Flex:** {_currency(FLEX[units])} prepaid, no compulsory subscription."
                     if units in FLEX else
                     "**Flex:** no single pack at that exact size; choose 25k, 100k, 250k or 1M.")
    for plan in ("team", "custom"):
        if plan not in plans:
            continue
        label = plan.title()
        if units > MAX_SELF_SERVICE:
            lines.append(f"**{label}:** contact support for a custom quote above 10M.")
            continue
        config = _custom_config(text) if plan == "custom" else {}
        try:
            value = _currency(quote_cents(plan, units, **config))
        except ValueError:
            lines.append(f"**{label}:** configuration needs a supported step or custom quote.")
            continue
        if plan == "custom" and config:
            details = ", ".join(f"{amount} {key}" for key, amount in config.items())
            period = f"per month ({details}; unspecified settings use the included defaults)"
        else:
            period = "per 30-day period" if plan == "team" else "per month, base configuration"
        lines.append(f"**{label}:** {value} {period}.")
    return "\n".join(lines) + _CHECKOUT
