"""Plan-aware alert capabilities and explicit owner-configured rule gates."""

from rest_framework.exceptions import ValidationError

from apps.billing.workspace_entitlements import effective_resource_plan

from .models import FailureAlertPreference, RecoveryAlertPreference

FREE_HOURLY_LIMIT = 1


def paid_alert_plan(account_id):
    return effective_resource_plan(account_id) in {"flex", "team", "custom"}


def active_failure_alert(preference, owner):
    from .tasks import owner_is_verified

    return bool(
        preference and preference.enabled and preference.owner_id == owner.pk
        and owner_is_verified(preference)
    )


def active_alert_rule(project, owner, *, recovery_available=None):
    from .recovery_tasks import available

    preference = FailureAlertPreference.objects.select_related("owner", "project").filter(
        project=project, enabled=True, owner=owner,
    ).first()
    if active_failure_alert(preference, owner):
        return True
    if recovery_available is None:
        recovery_available = available(project)
    if not recovery_available:
        return False
    recovery = RecoveryAlertPreference.objects.select_related("owner", "project").filter(
        project=project, enabled=True, owner=owner, enabled_at__isnull=False,
    ).first()
    return active_failure_alert(recovery, owner)


def require_active_alert_rule(project, owner):
    if not active_alert_rule(project, owner):
        raise ValidationError({"detail": "Enable a notification rule before changing settings."})
