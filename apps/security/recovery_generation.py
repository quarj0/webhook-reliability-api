"""Invalidates pre-recovery browser and API MFA proof generations."""

from django.contrib.auth import logout
from django.core.cache import cache

from apps.security.mfa import sign_in_identity_stamp
from apps.security.models import RecoveryIdentity

SESSION_RECOVERY_EPOCH = "hookstride_recovery_epoch"


def current_recovery_epoch(user):
    value = (RecoveryIdentity.objects.filter(user=user)
             .values_list("recovery_epoch", flat=True).first())
    return str(value) if value else None


def bind_api_challenge(key, user, *, timeout):
    cache.set(key + ":recovery_epoch", current_recovery_epoch(user) or "unrecovered", timeout)
    cache.set(key + ":identity_stamp", sign_in_identity_stamp(user), timeout)


def api_challenge_current(key, user):
    if cache.get(key + ":identity_stamp") != sign_in_identity_stamp(user):
        return False
    current = current_recovery_epoch(user)
    admitted = cache.get(key + ":recovery_epoch")
    if current is None:
        # Backward compatible for users never recovered. A previously recovered
        # user must have a current bound proof; a missing stamp never suffices.
        return admitted in (None, "unrecovered")
    return admitted == current


def bind_browser_session(sender, request, user, **kwargs):
    if request is not None:
        request.session[SESSION_RECOVERY_EPOCH] = current_recovery_epoch(user) or "unrecovered"


def invalidate_stale_browser_session(request):
    if request.user.is_authenticated:
        current = current_recovery_epoch(request.user)
        if current and request.session.get(SESSION_RECOVERY_EPOCH) != current:
            logout(request)
