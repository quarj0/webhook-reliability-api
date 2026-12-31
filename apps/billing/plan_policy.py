"""Approved tier entitlements for the staged rollout. Ops drafts are separate."""

from django.conf import settings

POLICY_VERSION = 1

# Owner-approved polling packaging. Keep these limits in the canonical plan
# policy, but do not expose them as active capabilities before runtime acceptance.
# Enterprise limits will come from the approved custom contract, not an
# unbounded fallback. Unknown plans receive no polling allocation.
POLLING_CONSUMER_GROUP_LIMITS = {"free": 1, "flex": 3, "team": 10}


def polling_consumer_group_limit(plan_code):
    return POLLING_CONSUMER_GROUP_LIMITS.get(plan_code, 0)

# Keep purchases and historical allowances in the existing billing records.
# These ceilings govern new resource admissions and never multiply on renewal.
RESOURCE_LIMITS = {
    "free": {
        "active_projects": 1,
        "active_api_keys": 3,
        "active_destinations": 3,
        "active_sources": 2,
        "active_routes": 5,
        "reference_bindings": 100,
        "registration_keys": 1,
    },
    "flex": {
        "active_projects": 3,
        "active_api_keys": 10,
        "active_destinations": 10,
        "active_sources": 5,
        "active_routes": 25,
        "reference_bindings": 1000,
        "registration_keys": 3,
    },
    "team": {
        "active_projects": 10,
        "active_api_keys": 25,
        "active_destinations": 25,
        "active_sources": 15,
        "active_routes": 100,
        "reference_bindings": 10000,
        "registration_keys": 10,
    },
}

FEATURE_PLANS = {
    "advanced_routing": frozenset({"flex", "team"}),
    "payload_transformations": frozenset({"flex", "team"}),
    "slack_alerts": frozenset({"flex", "team"}),
    "paid_notification_credits": frozenset({"flex", "team"}),
    "custom_webhook_alerts": frozenset({"team"}),
    "bulk_replay": frozenset({"flex", "team"}),
    "advanced_recovery": frozenset({"team"}),
    "advanced_analytics": frozenset({"team"}),
}


def plan_resource_limits(resource, setting_suffix):
    # Product defaults are not deployment variables. Explicit Django settings
    # remain usable by isolated policy regression fixtures.
    limits = {}
    for plan, resources in RESOURCE_LIMITS.items():
        approved = resources[resource]
        configured = getattr(settings, f"HOOKSTRIDE_{plan.upper()}_{setting_suffix}", None)
        if configured is None:
            limits[plan] = approved
        elif settings.HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED:
            limits[plan] = min(approved, configured)
        else:
            limits[plan] = configured
    return limits


def active_project_limits():
    return {
        **plan_resource_limits("active_projects", "ACTIVE_PROJECT_LIMIT"),
        "free": RESOURCE_LIMITS["free"]["active_projects"],
    }

# Canonical custom-contract product entitlements. Negotiated event/project
# quotas are not defined by this feature package and are never inferred.
ENTERPRISE_CONTRACT_FEATURES = frozenset({"saml_sso", "mtls"})
CUSTOMER_PORTAL_PLANS = frozenset({"flex", "team", "custom"})
