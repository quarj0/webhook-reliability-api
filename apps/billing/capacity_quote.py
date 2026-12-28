"""Versioned non-payable capacity planning using existing product policy only."""

import hashlib
import json

from django.conf import settings

from apps.billing.continuity_pricing import candidate_catalog
from apps.billing.plan_policy import (
    ENTERPRISE_CONTRACT_FEATURES,
    POLICY_VERSION,
    RESOURCE_LIMITS,
    active_project_limits,
    plan_resource_limits,
)

SCHEMA_VERSION = 2
UNLIMITED_CAPACITY_KEYS = frozenset({"project_sources", "project_api_keys"})
PLAN_ORDER = ("free", "flex", "team")
CAPACITY_KEYS = {
    "workspace_projects": ("active_projects", "ACTIVE_PROJECT_LIMIT"),
    "project_api_keys": ("active_api_keys", "ACTIVE_API_KEY_LIMIT"),
    "project_destinations": ("active_destinations", "ACTIVE_DESTINATION_LIMIT"),
    "project_sources": ("active_sources", "ACTIVE_SOURCE_LIMIT"),
    "project_routes": ("active_routes", "ACTIVE_ROUTE_LIMIT"),
    "project_reference_bindings": ("reference_bindings", "REFERENCE_BINDING_LIMIT"),
    "project_registration_keys": ("registration_keys", "REGISTRATION_KEY_LIMIT"),
}
RESOURCE_KEYS = (*CAPACITY_KEYS, "retention_days")


def _checked_limit(limit):
    # An unbounded, absent or invalid setting is not a publishable capacity.
    if type(limit) is not int or limit < 0:
        return None
    return limit


def capacity_catalog():
    limits = {}
    for public_name, (policy_name, setting_suffix) in CAPACITY_KEYS.items():
        limits[public_name] = (
            active_project_limits()
            if public_name == "workspace_projects"
            else plan_resource_limits(policy_name, setting_suffix)
        )
    limits["retention_days"] = {
        "free": settings.WEBHOOK_FREE_LOG_RETENTION_DAYS,
        "flex": settings.WEBHOOK_EVENT_RETENTION_DAYS,
        "team": settings.WEBHOOK_TEAM_LOG_RETENTION_DAYS,
    }
    return {
        plan: {
            name: min(limit, RESOURCE_LIMITS[plan][CAPACITY_KEYS[name][0]])
            if name in CAPACITY_KEYS and limit is not None
            else limit
            for name in RESOURCE_KEYS
            for limit in [_checked_limit(limits[name].get(plan))]
        }
        for plan in PLAN_ORDER
    }


def proposed_security_features(plan):
    """Advisory plan fit, not evidence of an active runtime entitlement."""
    row = candidate_catalog()["plans"][plan]
    return sorted(feature for feature in ENTERPRISE_CONTRACT_FEATURES if row[feature])


def catalog_revision(catalog):
    data = {
        "schema_version": SCHEMA_VERSION,
        "policy_version": POLICY_VERSION,
        "plans": catalog,
        "enterprise_features": sorted(ENTERPRISE_CONTRACT_FEATURES),
        "plan_order": PLAN_ORDER,
        "unlimited_resources": sorted(UNLIMITED_CAPACITY_KEYS),
        "proposed_security_features": {
            plan: proposed_security_features(plan) for plan in PLAN_ORDER
        },
    }
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def capacity_selection(catalog, *, resources, enterprise_features):
    unknown = set(resources) - set(RESOURCE_KEYS)
    if unknown or not set(enterprise_features) <= ENTERPRISE_CONTRACT_FEATURES:
        raise ValueError("Unknown capacity requirement")
    if not resources and not enterprise_features:
        raise ValueError("At least one capacity requirement is necessary")
    if any(type(count) is not int or count <= 0 for count in resources.values()):
        raise ValueError("Expected positive whole-number requirements")

    options = []
    for plan in PLAN_ORDER:
        matched = True
        mismatches = []
        for name in RESOURCE_KEYS:
            if name not in resources:
                continue
            limit = catalog[plan][name]
            if name in UNLIMITED_CAPACITY_KEYS and limit is None:
                continue
            if limit is None or resources[name] > limit:
                matched = False
                mismatches.append(
                    {
                        "resource": name,
                        "required": resources[name],
                        "policy_limit": limit,
                        "reason": "unverified_policy" if limit is None else "above_policy",
                    },
                )
        unmet_features = sorted(set(enterprise_features) - set(proposed_security_features(plan)))
        options.append({
            "plan_code": plan,
            "resource_fit": matched,
            "unmet": mismatches,
            "feature_fit": not unmet_features,
            "unmet_features": unmet_features,
        })

    # These are standardized geometry choices, not economic recommendations.
    # Enterprise hardware/usage and runtime are never inferred from the feature package.
    resource_match = next(
        (option["plan_code"] for option in options if option["resource_fit"]), None
    )
    match = next(
        (
            option["plan_code"] for option in options
            if option["resource_fit"] and option["feature_fit"]
        ),
        None,
    )
    return {
        "options": options,
        "unlimited_resources": sorted(UNLIMITED_CAPACITY_KEYS),
        "lowest_standard_resource_fit": resource_match,
        "standard_fit": match,
        "commercial_review_required": match is None,
        "payment_available": False,
    }
