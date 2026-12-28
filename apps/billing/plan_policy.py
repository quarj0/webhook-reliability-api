"""Approved tier entitlements for the staged rollout. Ops drafts are separate."""

from dataclasses import dataclass

from django.conf import settings

POLICY_VERSION = 1

# Source connections do not consume a commercial resource-count allowance.
UNLIMITED_CONNECTION_RESOURCES = frozenset({"active_sources", "active_api_keys"})

AUTO_REPLAY_ON_RECOVERY = "successful_delivery"
AUTO_REPLAY_SCHEDULED = "scheduled_sweeps"
AUTO_REPLAY_WINDOW_HOURS = 48
TESTING_AUTO_REPLAY_WINDOW_HOURS = 24


@dataclass(frozen=True)
class AutoReplayPlan:
    max_replays_per_event: int
    triggers: tuple[str, ...]


# Owner-approved product ceilings. Automatic replay keeps the original event
# and does not spend an extra allowance unit. These are not retry counts.
# Persisted preferences must be re-authorized against the current plan.
AUTO_REPLAY_PLAN_LIMITS = {
    "free": AutoReplayPlan(0, ()),
    "flex": AutoReplayPlan(3, (AUTO_REPLAY_ON_RECOVERY,)),
    "team": AutoReplayPlan(10, (AUTO_REPLAY_ON_RECOVERY, AUTO_REPLAY_SCHEDULED)),
    "custom": AutoReplayPlan(10, (AUTO_REPLAY_ON_RECOVERY, AUTO_REPLAY_SCHEDULED)),
}


def auto_replay_plan_limits(plan_code):
    return AUTO_REPLAY_PLAN_LIMITS.get(plan_code, AUTO_REPLAY_PLAN_LIMITS["free"])


# Owner-approved polling packaging. Keep these limits in the canonical plan
# policy, but do not expose them as active capabilities before runtime acceptance.
# Enterprise limits will come from the approved custom contract, not an
# unbounded fallback. Unknown plans receive no polling allocation.
POLLING_CONSUMER_GROUP_LIMITS = {"free": 1, "flex": 3, "team": 10, "custom": 10}


def polling_consumer_group_limit(plan_code):
    return POLLING_CONSUMER_GROUP_LIMITS.get(plan_code, 0)

# Keep purchases and historical allowances in the existing billing records.
# These ceilings govern new resource admissions and never multiply on renewal.
RESOURCE_LIMITS = {
    "free": {
        "active_projects": 1,
        "active_api_keys": None,
        "active_destinations": 3,
        "active_sources": None,
        "active_routes": 5,
        "reference_bindings": 100,
        "registration_keys": 1,
    },
    "flex": {
        "active_projects": 3,
        "active_api_keys": None,
        "active_destinations": 10,
        "active_sources": None,
        "active_routes": 25,
        "reference_bindings": 1000,
        "registration_keys": 3,
    },
    "team": {
        "active_projects": 10,
        "active_api_keys": None,
        "active_destinations": 25,
        "active_sources": None,
        "active_routes": 100,
        "reference_bindings": 10000,
        "registration_keys": 10,
    },
}

CUSTOMER_PORTAL_PLANS = frozenset({"flex", "team", "custom"})

FEATURE_PLANS = {
    "advanced_routing": frozenset({"flex", "team", "custom"}),
    "payload_transformations": frozenset({"flex", "team", "custom"}),
    "slack_alerts": frozenset({"flex", "team", "custom"}),
    "paid_notification_credits": frozenset({"flex", "team", "custom"}),
    "custom_webhook_alerts": frozenset({"team", "custom"}),
    "bulk_replay": frozenset({"flex", "team", "custom"}),
    "advanced_recovery": frozenset({"team", "custom"}),
    "advanced_analytics": frozenset({"team", "custom"}),
}


SUPPORT_TIERS = {"free": "limited", "flex": "standard", "team": "priority", "custom": "priority"}
CHAT_HOURLY_LIMITS = {"limited": 60, "standard": 120, "priority": 180}


def commercial_features(plan):
    tier = "team" if plan == "custom" else plan
    return {
        **{key: tier in plans for key, plans in FEATURE_PLANS.items()},
        "customer_portal": plan in CUSTOMER_PORTAL_PLANS,
        "white_label_portal": plan in CUSTOMER_PORTAL_PLANS,
        "automatic_replay": auto_replay_plan_limits(plan).max_replays_per_event > 0,
        "scheduled_replay": AUTO_REPLAY_SCHEDULED in auto_replay_plan_limits(plan).triggers,
        "mtls": tier in ("flex", "team"),
        "saml_sso": tier == "team",
        "audit_export": tier == "team",
        "priority_support": SUPPORT_TIERS.get(plan) == "priority",
        "manual_replay": True,
        "signed_delivery": True,
        "automatic_retries": True,
        "delivery_logs": True,
        "email_alerts": True,
        "local_forwarding": True,
        "polling_streams": True,
        "team_invitations": tier in ("flex", "team"),
        "custom_portal_domain": tier == "team",
        "portal_domain_addon": tier == "flex",
    }


def plan_resource_limits(resource, setting_suffix):
    # Product defaults are not deployment variables. Explicit Django settings
    # remain usable by isolated policy regression fixtures.
    limits = {}
    for plan, resources in RESOURCE_LIMITS.items():
        approved = resources[resource]
        if resource in UNLIMITED_CONNECTION_RESOURCES:
            limits[plan] = None
            continue
        configured = getattr(settings, f"HOOKSTRIDE_{plan.upper()}_{setting_suffix}", None)
        if configured is None:
            limits[plan] = approved
        elif settings.HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED:
            limits[plan] = min(approved, configured)
        else:
            limits[plan] = configured
    # Custom inherits only existing standard Team ceilings. Its configured
    # project allowance is resolved from the verified paid period, not here.
    if resource != "active_projects":
        limits["custom"] = limits["team"]
    return limits


def active_project_limits():
    return {
        **plan_resource_limits("active_projects", "ACTIVE_PROJECT_LIMIT"),
        "free": RESOURCE_LIMITS["free"]["active_projects"],
    }


# Canonical custom-contract product entitlements. Negotiated event/project
# quotas are not defined by this feature package and are never inferred.
ENTERPRISE_CONTRACT_FEATURES = frozenset({"saml_sso", "mtls"})
