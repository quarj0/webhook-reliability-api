"""Opt-in capacity for customer-managed active destinations."""
from rest_framework.exceptions import PermissionDenied

from apps.billing.plan_policy import plan_resource_limits
from apps.billing.workspace_entitlements import effective_resource_plan, lock_workspace


def _limits():
    return plan_resource_limits("active_destinations", "ACTIVE_DESTINATION_LIMIT")


def lock_destination_capacity(project):
    """Acquire before endpoint row locks; caller must be in a transaction."""
    if any(limit is not None for limit in _limits().values()):
        lock_workspace(project.account_id)
        return True
    return False


def destination_capacity(project):
    from apps.webhooks.models import Endpoint

    limits = _limits()
    if all(limit is None for limit in limits.values()):
        return None
    limit = limits[effective_resource_plan(project.account_id)]
    if limit is None:
        return None
    active = Endpoint.objects.filter(project=project, is_active=True).count()
    return active, limit


def require_destination_slot(project):
    capacity = destination_capacity(project)
    if capacity is not None and capacity[0] >= capacity[1]:
        raise PermissionDenied({
            "detail": (
                "This project has reached its active destination limit. "
                "Pause another destination before activating a new one."
            ),
            "code": "PROJECT_DESTINATION_LIMIT",
        })
