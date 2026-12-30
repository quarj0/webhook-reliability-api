"""Optional authenticator policy for customer browser sessions."""

from django.conf import settings

from apps.controlplane.models import UserMFA


def authenticator_optional(user):
    return settings.DASHBOARD_OPTIONAL_MFA and not (user.is_staff or user.is_superuser)


def deferred_enrollment(user):
    return authenticator_optional(user) and UserMFA.objects.filter(
        user=user, confirmed_at__isnull=True, enrollment_deferred=True,
    ).exists()
