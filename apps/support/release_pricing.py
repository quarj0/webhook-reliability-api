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
PAYLOAD_UNIT_BYTES = _CATALOG["credit_unit_policy"]["unit_bytes"]
MAX_PAYLOAD_BYTES = _CATALOG["credit_unit_policy"]["max_payload_bytes"]

_PRICE = re.compile(
    r"\b(?:price[sd]?|pricing|cost[sd]?|how much|charge[sd]?|quote|pay|what are the plans)\b"
)
_EXCLUDED = re.compile(
    r"\b(?:overage|automatic(?:ally)?|retries?|retrying|fail(?:ed|ure|s)?|"
    r"refunds?|disputes?|chargeback|idempotent|metering|payload|ki[b]?|"
    r"per event|per request|already paid|payment reference|receipt|"
    r"held|hold|held_for_credits|expired_for_credits|replay|redeliver|202|429|503)\b"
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


def flex_estimate_cents(units):
    """Match the public calculator's descending-pack estimate, not checkout."""
    if not 0 <= units <= MAX_SELF_SERVICE:
        raise ValueError("outside supported estimate")
    remainder = units
    total = 0
    for pack, cents in sorted(FLEX.items(), reverse=True):
        count, remainder = divmod(remainder, pack)
        total += count * cents
    if remainder:
        total += FLEX[min(FLEX)]
    return total


def _schedule():
    free, flex, team, custom = (PLANS[name] for name in ("free", "flex", "team", "custom"))
    packs = ", ".join(f"{units:,}/{_currency(cents)}" for units, cents in FLEX.items())
    parts = [
        f"- **Free:** $0/month, {free['included_units']:,} credits; "
        f"{free['retention_days']}-day retention. Unused allowance does not carry over.",
        f"- **Flex:** prepaid packs {packs}; {flex['retention_days']}-day retention. "
        "Only eligible unused active prepaid credits carry forward.",
        f"- **Team:** {_currency(team['base_cents'])}/30 days includes "
        f"{team['included_units']:,} credits and {team['retention_days']}-day retention. "
        "Unused period allowance expires; no rollover.",
        f"- **Custom:** from {_currency(custom['base_cents'])}/month includes "
        f"{custom['included_units']:,} credits. Configure projects, retention and "
        "shared delivery capacity. Included monthly allowance resets each contracted "
        "period; no automatic carryover unless explicitly contracted.",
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


def _exhaustion_note(text):
    if not re.search(
        r"\b(?:overages?|exceed|exhaust|run out|out of credits|more than included|"
        r"more than (?:the |my )?allowance|go over|use more)\b", text,
    ):
        return ""
    return (
        "\n\nNo surprise postpaid overages. Funded deliveries continue; eligible v2 "
        "events may receive a negotiated 202 hold for up to 24 hours. Replenishing "
        "before expiry can fund the original event; expired holds are not delivered "
        "or charged. If intake cannot accept the event, honor the retryable 429/503 "
        "and its Retry-After. [Billing policy](https://hookstride.com/billing-policy)."
    )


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


_CREDIT_LIFECYCLE = re.compile(
    r"\b(?:roll(?:s|ed|ing)?[ -]*over|rollover|carry|carries|carried|carrying|"
    r"expir(?:e[sd]?|ing|y|ation)|reset(?:s|ting)?|renew(?:s|ed|ing|al)?|"
    r"lose|lost|forfeit|next (?:month|period|cycle))\b"
)
_CREDIT_CONTEXT = re.compile(
    r"\b(?:credits?|allowance[s]?|quota[s]?|prepaid|packs?|paid plans?|"
    r"billing|subscriptions?|paid period|balance[s]?)\b"
)
_NON_CREDIT_EXPIRY = re.compile(
    r"\b(?:api keys?|tokens?|sessions?|signing secrets?|certificates?|"
    r"retention|receipts?|held_for_credits|credit hold)\b"
)
_CREDIT_TERMS = (
    "**Only unused, active Flex prepaid credits carry forward** under their recorded "
    "purchase terms. This is not a general paid-plan benefit.\n"
    "- **Free:** the included allowance resets each calendar month; unused credits "
    "do not carry over.\n"
    "- **Flex:** eligible unused prepaid credits remain available while active; "
    "buy packs as needed, with no automatic renewal.\n"
    "- **Team:** the included allowance resets each 30-day paid period. "
    "Unused Team allowance expires at the end of that paid period; it does not roll over. "
    "Optional renewal does not roll unused allowance into the next period.\n"
    "- **Custom:** the included monthly allowance resets each contracted period. "
    "There is no automatic carryover unless explicitly provided in the contract.\n\n"
    "Separately purchased Flex credits retain their own recorded eligibility and "
    "purchase terms, even alongside a Team or Custom plan where applicable. "
    "Renewals require owner authorization and do not change recorded terms. "
    "Event retention is separate. Existing purchases keep their recorded terms. "
    "This is policy guidance, not a checkout or charge. Review your authenticated "
    "workspace billing for your actual balance and renewal terms. "
    "[Billing and Refund Policy](https://hookstride.com/billing-policy)."
)


def _credit_terms_question(text):
    # Recognize plan/credit lifecycle questions without treating a token, event
    # receipt, or 24-hour hold expiry as the billing-period reset.
    lifecycle = _CREDIT_LIFECYCLE.search(text) or re.search(
        r"\b(?:what happens to|what becomes of|where do)\b.{0,60}\b"
        r"(?:unused|leftover)\b", text,
    )
    if not lifecycle or _NON_CREDIT_EXPIRY.search(text) or re.search(
        r"\b(?:refunds?|chargebacks?|disputes?|payment references?|"
        r"held_for_credits|expired_for_credits|credit_hold_expires_at|credit hold)\b", text,
    ):
        return False
    # Explain lifecycle policy, never take over authenticated balance queries or
    # imperative purchase/renewal/cancellation requests from their guarded flows.
    if re.search(
        r"\b(?:cancel|deactivate|upgrade|downgrade|subscribe|verify payment|"
        r"stop renewal|change renewal)\b|"
        r"^(?:(?:please|can you|could you|would you)\s+)?"
        r"(?:renew|buy|purchase|add credits)\b", text,
    ):
        return False
    if re.search(r"\b(?:how many|show|check|read)\b", text) and re.search(
        r"\b(?:my|our|current|remain(?:ing|s)?|left|do i have|do we have)\b", text,
    ) and not re.search(r"\b(?:roll(?:s|ing)?[ -]*over|carry|expire|reset|renew)\b", text):
        return False
    if _CREDIT_CONTEXT.search(text):
        return True
    return bool((_PLAN.search(text) or re.search(r"\bplans?\b", text))
                and not re.search(r"\b(?:events?|deliveries)\b", text))


def _credit_terms_followup(text):
    # Only a bounded active pricing/credit context can disambiguate pronouns.
    return bool(re.fullmatch(
        r"(?:and |but )?(?:does|do|will|can) (?:it|they|these|those|"
        r"credits|the credits|unused credits) (?:expire|reset|renew|roll[ -]?over|"
        r"carry (?:over|forward)|last (?:into|until) next (?:month|period))"
        r"(?: automatically)?[?.! ]*", text,
    ))


def is_credit_terms_balance_query(question, answer):
    """Allow only a genuine current-balance read alongside deterministic lifecycle policy."""
    text = question.casefold().strip()
    return bool(
        answer and _CREDIT_TERMS in answer
        and re.search(r"\b(?:credits?|allowance|quota|balance)\b", text)
        and re.search(r"\b(?:my|our|this workspace|selected workspace|do i have|do we have)\b", text)
        and re.search(r"\b(?:how many|how much|show|check|read|current)\b", text)
        and not re.search(r"\b(?:buy|purchase|cancel|upgrade|downgrade|subscribe|refund)\b", text)
    )


def _pricing_question(text):
    # Price comparisons must take precedence over generic usage-policy answers,
    # but refund, metering, exhausted-credit and charge disputes are separate.
    personal = re.search(
        r"\b(?:my (?:current )?(?:bill|plan|payment|subscription|balance)|"
        r"actual charge|already charged|(?:do i|do we) have|"
        r"(?:my|our) (?:unused |remaining |current )?credits?)\b|"
        r"\b(?:how many|show|check|read)\b.{0,100}\b(?:remain(?:ing|s)?|left)\b", text,
    )
    plan_terms = _PLAN.search(text) and re.search(
        r"\b(?:how many|what|included)\b.{0,45}\b(?:credits?|allowance|plans?)\b", text,
    )
    all_plans = bool(re.search(r"\b(?:all (?:your |the )?plans|what are the plans)\b", text))
    return bool((_PRICE.search(text) or plan_terms or all_plans)
                and (all_plans or not _EXCLUDED.search(text)) and not personal)


def _pricing_context(questions):
    active, quantity, plans, terms = False, None, set(), False
    for question in questions[-4:]:
        text = question.casefold().strip()
        if _credit_terms_question(text) or (active and _credit_terms_followup(text)):
            active, terms = True, True
            plans = _plan_names(text) or plans
        elif _pricing_question(text):
            active, terms = True, False
            quantity = _quantity(text)
            plans = _plan_names(text)
        elif active and _SHORT_PLAN.fullmatch(text):
            plans = _plan_names(text)
        elif active and re.fullmatch(
            r"(?:and |what about |how about |for )(?:a|one) million[?.! ]*", text,
        ):
            quantity = (1_000_000, False)
        elif active and _quantity(text) and re.match(
            r"^(?:and|what about|how about|for|with)\b", text,
        ):
            quantity = _quantity(text)
            plans = _plan_names(text) or plans
        else:
            # Unrelated, negated or ambiguous requests clear pricing context;
            # this context never authorizes a ticket or a payment.
            active, quantity, plans, terms = False, None, set(), False
    return active, quantity, plans, terms


def release_price_answer(question, previous_user_question="", *, prior_questions=None):
    text = question.casefold().strip()
    prior = previous_user_question.casefold().strip()
    prior_active, prior_quantity, prior_plans, prior_terms = _pricing_context(
        [prior] if prior_questions is None else prior_questions,
    )
    plans = _plan_names(text)
    quantity = _quantity(text)
    terms_requested = (_credit_terms_question(text) or
                       (prior_active and _credit_terms_followup(text)) or
                       (prior_active and prior_terms and _SHORT_PLAN.fullmatch(text)))
    if terms_requested and not (_PRICE.search(text) and _pricing_question(text)):
        return _CREDIT_TERMS
    terms_note = "\n\n" + _CREDIT_TERMS if terms_requested else ""
    if _pricing_question(text):
        if not quantity and re.search(r"\b(?:ghs|cedis|eur|euros)\b", text):
            quantity = prior_quantity if prior_active else None
            if not plans:
                plans = prior_plans
    elif prior_active and _SHORT_PLAN.fullmatch(text):
        quantity = prior_quantity
    elif prior_active and re.fullmatch(
        r"(?:and |what about |how about |for )(?:a|one) million[?.! ]*", text,
    ):
        quantity = (1_000_000, False)
    elif prior_active and quantity and re.match(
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
        return _schedule() + _exhaustion_note(text) + terms_note + _CHECKOUT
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
        lines.append("- **Free:** $0 within the 50,000 monthly allowance."
                     if units <= FREE else "- **Free:** 50,000/month; this exceeds the allowance.")
    if "flex" in plans:
        if units > MAX_SELF_SERVICE:
            lines.append("- **Flex:** contact support for a capacity estimate above 10M.")
        else:
            estimate = flex_estimate_cents(units)
            lines.append(
                f"- **Flex:** {_currency(estimate)} prepaid, no compulsory subscription. "
                "Uses the same covering pack calculation as Pricing."
            )
            if units not in FLEX:
                larger = next(
                    ((pack, cents) for pack, cents in FLEX.items()
                     if pack >= units and cents < estimate),
                    None,
                )
                if larger:
                    lines.append(
                        f"  A larger {larger[0]:,} pack costs {_currency(larger[1])}, "
                        "if you prefer to buy more credits."
                    )
    for plan in ("team", "custom"):
        if plan not in plans:
            continue
        label = plan.title()
        if units > MAX_SELF_SERVICE:
            lines.append(f"- **{label}:** contact support for a custom quote above 10M.")
            continue
        config = _custom_config(text) if plan == "custom" else {}
        try:
            value = _currency(quote_cents(plan, units, **config))
        except ValueError:
            lines.append(f"- **{label}:** configuration needs a supported step or custom quote.")
            continue
        if plan == "custom" and config:
            labels = {"projects": "projects", "retention": "days retention",
                      "throughput": "deliveries/s"}
            details = ", ".join(f"{amount} {labels[key]}" for key, amount in config.items())
            period = f"per month ({details}; unspecified settings use the included defaults)"
        else:
            period = "per 30-day period" if plan == "team" else "per month, base configuration"
        lines.append(f"- **{label}:** {value} {period}.")
    return "\n".join(lines) + _exhaustion_note(text) + terms_note + _CHECKOUT


def pricing_request_summary(question):
    """Extract only bounded, typed quote intent from an authorized prior turn."""
    text = question.casefold().strip()
    if not _pricing_question(text):
        return None
    quantity = _quantity(text)
    if not quantity or quantity[1]:
        return None
    credits, _ = quantity
    if not 0 < credits <= MAX_SELF_SERVICE:
        return "Capacity enquiry above the self-service estimate limit."
    plans = ", ".join(plan.title() for plan in sorted(_plan_names(text)))
    suffix = f" ({plans})" if plans else ""
    return f"Requested capacity estimate: {credits:,} credits{suffix}. No purchase authorized."
