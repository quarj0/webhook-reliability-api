"""Default offers; existing operator overrides remain authoritative."""

from django.core.exceptions import ImproperlyConfigured

STAGING_API_HOST = "api-dev.hookstride.com"
PRODUCTION_API_HOST = "api.hookstride.com"
STAGING_FRONTEND_ORIGIN = "https://hookstride-dev.quarjoba.workers.dev"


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


def verify_dev_sandbox_key(secret):
    """Allow offline previews, but never enable revised sandbox offers with a live key."""
    key = secret.strip()
    if key and (not key.startswith("sk_test_") or key == "sk_test_"):
        raise ImproperlyConfigured(
            "The revised dev billing catalog requires Paystack test mode or disabled checkout."
        )

def is_isolated_staging_catalog_host(allowed_hosts):
    hosts = {host.strip().lower().rstrip(".") for host in allowed_hosts}
    return (
        STAGING_API_HOST in hosts
        and PRODUCTION_API_HOST not in hosts
        and not any(host == "*" or host.startswith(".") for host in hosts)
    )


def valid_staging_catalog_scope(*, allowed_hosts, frontend_origin, override):
    return (
        is_isolated_staging_catalog_host(allowed_hosts)
        and frontend_origin == STAGING_FRONTEND_ORIGIN
        and not override
    )


def verify_revised_staging_catalog(*, allowed_hosts, frontend_origin, paystack_key, override):
    verify_dev_sandbox_key(paystack_key)
    if not valid_staging_catalog_scope(
        allowed_hosts=allowed_hosts, frontend_origin=frontend_origin, override=override,
    ):
        raise ImproperlyConfigured(
            "The revised billing catalog requires isolated canonical staging with no override."
        )


def preserves_staging_legacy_settlement(*, allowed_hosts, frontend_origin, paystack_key, override):
    """Keep the prior default resolver for old references; never authorize a payment."""
    key = paystack_key.strip()
    return (
        valid_staging_catalog_scope(
            allowed_hosts=allowed_hosts, frontend_origin=frontend_origin, override=override,
        )
        and key.startswith("sk_test_")
        and key != "sk_test_"
    )


def staging_catalog_preview(*, allowed_hosts, frontend_origin, paystack_key, override, revised):
    """Non-purchasable projection; never feeds live prices or entitlement checks."""
    if (
        frontend_origin != STAGING_FRONTEND_ORIGIN
        or not is_isolated_staging_catalog_host(allowed_hosts)
        or override
        or revised
    ):
        return None
    try:
        verify_dev_sandbox_key(paystack_key)
    except ImproperlyConfigured:
        return None
    free, offers = catalog_defaults(revised=True)
    return {
        "mode": "preview_only",
        "default_event_quota": free,
        "offers": offers,
    }
