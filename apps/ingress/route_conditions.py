"""Small declarative, typed predicate sets; never execute customer code."""
import hashlib
import json
import math
import re

from django.conf import settings

from apps.billing.plan_policy import FEATURE_PLANS
from apps.billing.workspace_entitlements import effective_resource_plan, plan_feature_available
from apps.events.delivery_plane import DjangoDeliveryDisabled, require_django_delivery
from apps.events.go_history import uses_go_history
from apps.ingress.native_setup import setup_providers_for_project
from apps.webhooks.models import Project

_PATH = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*\Z")
_MISSING = object()
_FORBIDDEN = {"__proto__", "constructor", "prototype"}


def legacy_advanced_route_plan_available(account_id):
    return effective_resource_plan(account_id) in FEATURE_PLANS["advanced_routing"]


def advanced_route_available(source, *, fleet_preparation=False):
    if not source.is_active:
        return False
    if source.uses_go:
        return (
            settings.WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED
            and plan_feature_available(source.project.account_id, "advanced_routing")
            and (
                source.provider == "shopify"
                or (source.go_managed and source.provider == "custom")
                or (
                    source.go_managed
                    and source.project.environment == Project.Environment.PRODUCTION
                    and source.project.django_admission_epoch is not None
                    and source.provider in setup_providers_for_project(
                        source.project_id, settings.GO_INBOUND_ORIGIN,
                    )
                )
            )
            and not source.reference_path
            and source.routing == "rules"
            and (fleet_preparation or uses_go_history(source.project))
        )
    if source.routing != "rules":
        return False
    try:
        require_django_delivery(source.project_id)
    except DjangoDeliveryDisabled:
        return False
    return legacy_advanced_route_plan_available(source.project.account_id)


def validate_conditions(value):
    if value == {}:
        return {}
    if not isinstance(value, dict) or set(value) != {"mode", "rules"}:
        raise ValueError("Use a condition mode and a list of rules.")
    if (
        value["mode"] not in ("all", "any") or not isinstance(value["rules"], list)
        or not 1 <= len(value["rules"]) <= 5
    ):
        raise ValueError("Choose all or any and provide 1 to 5 rules.")
    rules = []
    for rule in value["rules"]:
        if not isinstance(rule, dict):
            raise ValueError("Each rule must be an object.")
        path, op = rule.get("path"), rule.get("op")
        if (not isinstance(path, str) or len(path) > 160 or not _PATH.fullmatch(path)
                or len(path.split(".")) > 8 or any(part in _FORBIDDEN for part in path.split("."))):
            raise ValueError("Use a bounded dotted JSON field path.")
        if op == "exists" and set(rule) == {"path", "op"}:
            rules.append({"path": path, "op": op})
            continue
        if op != "eq" or set(rule) != {"path", "op", "value"}:
            raise ValueError("Choose equality or existence.")
        val = rule["value"]
        if val is not None and type(val) not in (str, int, float, bool):
            raise ValueError("Equality requires a scalar JSON value.")
        if isinstance(val, str) and len(val) > 255:
            raise ValueError("Equality text is too long.")
        if type(val) in (int, float) and (abs(val) > 9007199254740991 or not math.isfinite(val)):
            raise ValueError("Equality number is out of range.")
        rules.append({"path": path, "op": op, "value": val})
    keys = [json.dumps(rule, sort_keys=True, ensure_ascii=True, allow_nan=False) for rule in rules]
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate conditions are not allowed.")
    if sum(map(len, keys)) > 4096:
        raise ValueError("Condition set is too large.")
    # Preserve display order; fingerprint is order independent.
    return {"mode": value["mode"], "rules": rules}


def condition_signature(conditions):
    if not conditions:
        return ""
    normalized = {"mode": conditions["mode"], "rules": sorted(
        json.dumps(rule, sort_keys=True, ensure_ascii=True, allow_nan=False)
        for rule in conditions["rules"]
    )}
    return hashlib.sha256(json.dumps(normalized, sort_keys=True).encode()).hexdigest()


def _get(data, path):
    for part in path.split("."):
        if not isinstance(data, dict) or part not in data:
            return _MISSING
        data = data[part]
    return data


def _equal(actual, expected):
    if actual is _MISSING:
        return False
    if type(actual) in (int, float) and type(expected) in (int, float):
        return actual == expected
    return type(actual) is type(expected) and actual == expected


def conditions_match(conditions, payload):
    try:
        checked = validate_conditions(conditions)
    except (ValueError, TypeError):
        return False
    if not checked:
        return True
    matches = []
    for rule in checked["rules"]:
        actual = _get(payload, rule["path"])
        matches.append(
            actual is not _MISSING if rule["op"] == "exists" else _equal(actual, rule["value"])
        )
    return all(matches) if checked["mode"] == "all" else any(matches)
