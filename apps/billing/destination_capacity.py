"""Opt-in capacity for customer-managed active destinations."""
from django.conf import settings
from rest_framework.exceptions import PermissionDenied

from apps.billing.workspace_entitlements import active_paid_subscriptions, lock_workspace


def _limits():
    return {
        "free": settings.HOOKSTRIDE_FREE_ACTIVE_DESTINATION_LIMIT,
        "team": settings.HOOKSTRIDE_TEAM_ACTIVE_DESTINATION_LIMIT,
        "flex": settings.HOOKSTRIDE_FLEX_ACTIVE_DESTINATION_LIMIT,
    }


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
    plans = set(active_paid_subscriptions(project.account_id).values_list("plan_code", flat=True))
    plan = "team" if "team" in plans else "flex" if "flex" in plans else "free"
    limit = limits[plan]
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
