"""Plan-scoped management capacity independent of event quotas."""
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.billing.workspace_entitlements import effective_resource_plan, lock_workspace


def _api_key_limits():
    return {
        "free": settings.HOOKSTRIDE_FREE_ACTIVE_API_KEY_LIMIT,
        "team": settings.HOOKSTRIDE_TEAM_ACTIVE_API_KEY_LIMIT,
        "flex": settings.HOOKSTRIDE_FLEX_ACTIVE_API_KEY_LIMIT,
    }


def lock_api_key_capacity(project):
    """Caller must be atomic. Acquire before any old key row for rotation."""
    if any(value is not None for value in _api_key_limits().values()):
        lock_workspace(project.account_id)


def active_api_key_limit(project):
    limits = _api_key_limits()
    if all(value is None for value in limits.values()):
        return None
    return limits[effective_resource_plan(project.account_id)]


def require_api_key_slot(project):
    from apps.webhooks.models import APIKey

    limit = active_api_key_limit(project)
    if limit is None:
        return
    used = APIKey.objects.filter(
        project_id=project.pk, is_active=True, revoked_at__isnull=True,
    ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())).count()
    if used >= limit:
        raise PermissionDenied({
            "detail": "This project has reached its active API key limit.",
            "code": "PROJECT_API_KEY_LIMIT",
        })
