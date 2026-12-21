"""Versioned commercial proposals; saving a draft never changes a purchase."""
import json

from django.db import transaction
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.response import Response

from .desk import StaffOpsView, audit
from .models import CommercialPolicy

# Bounds protect the editor from unbounded or nonsensical values. Actual
# infrastructure capacity must still be verified before activating a proposal.
NUMERIC_FIELDS = {
    "event_units": (1, 100_000_000),
    "active_projects": (1, 100),
    "active_api_keys": (1, 1000),
    "active_destinations": (1, 1000),
    "active_sources": (1, 1000),
    "active_routes": (1, 10000),
    "reference_bindings": (1, 1_000_000),
    "registration_keys": (1, 1000),
    "retention_days": (1, 365),
}
FEATURE_FIELDS = {
    "advanced_routing", "payload_transformations", "slack_alerts",
    "paid_notification_credits", "custom_webhook_alerts",
    "advanced_recovery", "advanced_analytics",
}


class CommercialPolicyUnavailable(APIException):
    status_code = 503
    default_detail = "Commercial policy storage unavailable."


def exact_object(value, fields):
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ValidationError("Unexpected or missing commercial policy fields.")
    return value


def bounded_int(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValidationError("Commercial policy value outside allowed bounds.")
    return value


def validate_configuration(configuration):
    exact_object(configuration, {"plans", "notification_pack"})
    plans = exact_object(configuration["plans"], {"free", "flex", "team"})
    for code, plan in plans.items():
        exact_object(plan, {*NUMERIC_FIELDS, *FEATURE_FIELDS, "price_minor"})
        for name, (low, high) in NUMERIC_FIELDS.items():
            bounded_int(plan[name], low, high)
        bounded_int(plan["price_minor"], 0 if code == "free" else 100,
                    0 if code == "free" else 1_000_000_000)
        for name in FEATURE_FIELDS:
            if type(plan[name]) is not bool:
                raise ValidationError("Commercial feature values must be boolean.")
        if code == "free" and plan["active_projects"] != 1:
            raise ValidationError("Free supports one active project.")
    pack = exact_object(configuration["notification_pack"], {
        "quantity", "amount_minor", "project_hour_limit", "workspace_hour_limit",
    })
    if any(value is not None for value in pack.values()):
        bounded_int(pack["quantity"], 1, 1_000_000)
        bounded_int(pack["amount_minor"], 100, 1_000_000_000)
        bounded_int(pack["project_hour_limit"], 1, 10000)
        bounded_int(pack["workspace_hour_limit"], pack["project_hour_limit"], 10000)
    return configuration


def policy_row(policy, user):
    return {
        "revision": policy.revision,
        "configuration": policy.configuration,
        "updated_at": policy.updated_at,
        "can_edit": user.is_superuser,
        "state": "draft",
        "live_activation_available": False,
    }


class CommercialPolicyView(StaffOpsView):
    def get(self, request):
        policy = CommercialPolicy.objects.filter(pk=1).first()
        if policy is None:
            raise CommercialPolicyUnavailable
        return Response(policy_row(policy, request.user))

    def post(self, request):
        if not request.user.is_superuser:
            raise PermissionDenied("Only a supervisor may edit commercial policy.")
        data = exact_object(request.data, {"expected_revision", "configuration"})
        revision = bounded_int(data["expected_revision"], 1, 2**63 - 2)
        configuration = validate_configuration(data["configuration"])
        with transaction.atomic():
            policy = CommercialPolicy.objects.select_for_update().filter(pk=1).first()
            if policy is None:
                raise CommercialPolicyUnavailable
            if policy.revision != revision:
                return Response({"detail": "Commercial policy changed. Reload."}, status=409)
            if configuration != policy.configuration:
                previous = policy.configuration
                policy.revision += 1
                policy.configuration = configuration
                policy.save(update_fields=["revision", "configuration", "updated_at"])
                audit(request.user, policy, "commercial.draft:" + json.dumps({
                    "revision": policy.revision, "before": previous, "after": configuration,
                }, sort_keys=True, separators=(",", ":")))
        return Response(policy_row(policy, request.user))
