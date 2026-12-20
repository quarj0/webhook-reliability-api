"""Bounded cleanup for opt-in local forwarding previews."""

from celery import shared_task
from django.conf import settings

from .local_forwarding import prune_expired_sessions
from .testing_retention import prune_testing_simulation_metadata


@shared_task
def prune_local_forwarding_sessions():
    if not (settings.WEBHOOK_INGRESS_ENABLED and settings.WEBHOOK_LOCAL_FORWARDING_ENABLED):
        return 0
    return prune_expired_sessions()



@shared_task
def prune_testing_simulations():
    if not settings.TESTING_WORKSPACE_STAGING:
        return 0
    return prune_testing_simulation_metadata()
