"""Plan-aware capacity for trusted references and narrow credentials."""
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.billing.workspace_entitlements import active_paid_subscriptions, lock_workspace


def _limits(kind):
    return {
        plan: getattr(settings, f"HOOKSTRIDE_{plan.upper()}_{kind.upper()}_LIMIT")
        for plan in ("free", "team", "flex")
    }


def lock_reference_capacity(project, kind):
    if any(value is not None for value in _limits(kind).values()):
        lock_workspace(project.account_id)


def reference_capacity(project, kind):
    from apps.ingress.models import ReferenceBinding, ReferenceRegistrationKey

    limits = _limits(kind)
    if all(value is None for value in limits.values()):
        return None
    plans = set(active_paid_subscriptions(project.account_id).values_list("plan_code", flat=True))
    plan = "team" if "team" in plans else "flex" if "flex" in plans else "free"
    limit = limits[plan]
    if limit is None:
        return None
    if kind == "reference_binding":
        count = ReferenceBinding.objects.filter(source__project=project).count()
    else:
        # Paused source/endpoint still occupies a slot until credential expiry
        # or revocation; reactivation cannot silently add credentials.
        count = ReferenceRegistrationKey.objects.filter(
            source__project=project, is_active=True, expires_at__gt=timezone.now(),
        ).count()
    return {"active": count, "limit": limit}


def require_reference_slot(project, kind):
    capacity = reference_capacity(project, kind)
    if capacity is not None and capacity["active"] >= capacity["limit"]:
        raise PermissionDenied({
            "detail": "This project has reached its " + kind.replace("_", " ") + " limit.",
            "code": "PROJECT_" + kind.upper() + "_LIMIT",
        })


@transaction.atomic
def get_or_create_binding(*, source, reference, defaults):
    from apps.ingress.models import ReferenceBinding

    lock_reference_capacity(source.project, "reference_binding")
    existing = ReferenceBinding.objects.filter(source=source, reference=reference).first()
    if existing is not None:
        return existing, False
    require_reference_slot(source.project, "reference_binding")
    return ReferenceBinding.objects.get_or_create(
        source=source, reference=reference, defaults=defaults,
    )
