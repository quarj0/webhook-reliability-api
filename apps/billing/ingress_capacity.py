"""Admission for customer-managed active ingress configuration."""
from django.conf import settings
from rest_framework.exceptions import PermissionDenied

from apps.billing.workspace_entitlements import active_paid_subscriptions, lock_workspace


def _limits(kind):
    return {
        plan: getattr(settings, f"HOOKSTRIDE_{plan.upper()}_ACTIVE_{kind.upper()}_LIMIT")
        for plan in ("free", "team", "flex")
    }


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
    plans = set(active_paid_subscriptions(project.account_id).values_list("plan_code", flat=True))
    plan = "team" if "team" in plans else "flex" if "flex" in plans else "free"
    limit = limits[plan]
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
