"""Default offers; existing operator overrides remain authoritative."""


def catalog_defaults(*, revised=False):
    quota = 250_000 if revised else 100_000
    credits = 25_000 if revised else 10_000
    return (
        50_000 if revised else 1_000,
        {
            "team": {
                "amount_minor": 19_900 if revised else 9_900,
                "currency": "GHS",
                "monthly_event_quota": quota,
                "billing_kind": "period",
                "description": f"{quota:,} event units per 30-day prepaid period.",
            },
            "flex": {
                "amount_minor": 3_000,
                "currency": "GHS",
                "monthly_event_quota": None,
                "billing_kind": "credits",
                "credits_per_purchase": credits,
                "description": f"{credits:,} prepaid event credits with no automatic renewal.",
            },
        },
    )
