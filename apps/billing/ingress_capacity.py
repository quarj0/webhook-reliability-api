"""Admission for customer-managed active ingress configuration."""
from rest_framework.exceptions import PermissionDenied

from apps.billing.plan_policy import plan_resource_limits
from apps.billing.workspace_entitlements import effective_resource_plan, lock_workspace


def _limits(kind):
    return plan_resource_limits(f"active_{kind}s", f"ACTIVE_{kind.upper()}_LIMIT")


def lock_ingress_capacity(project):
    """Call inside a transaction, before project, source or route row locks."""
    if any(value is not None for kind in ("source", "route") for value in _limits(kind).values()):
        lock_workspace(project.account_id)
        return True
    return False


def ingress_capacity(project, kind):
    from apps.ingress.models import EventRoute, IncomingSource

    limits = _limits(kind)
    if all(value is None for value in limits.values()):
        return None
    limit = limits[effective_resource_plan(project.account_id)]
    if limit is None:
        return None
    if kind == "source":
        used = IncomingSource.objects.filter(project=project, is_active=True).count()
    else:
        used = EventRoute.objects.filter(source__project=project, is_active=True).count()
    return {"active": used, "limit": limit}


def require_ingress_slot(project, kind):
    capacity = ingress_capacity(project, kind)
    if capacity is not None and capacity["active"] >= capacity["limit"]:
        raise PermissionDenied({
            "detail": (
                f"This project has reached its active {kind} limit. "
                f"Disable an existing {kind} before activating another."
            ),
            "code": f"PROJECT_{kind.upper()}_LIMIT",
        })
