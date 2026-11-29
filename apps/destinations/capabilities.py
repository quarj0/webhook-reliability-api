"""Only advertise atomic contract creation where the delivery runtime uses it."""

from django.conf import settings

from apps.events.go_history import uses_go_history


def atomic_destination_contract_available(project):
    return bool(settings.WEBHOOK_INGRESS_ENABLED and not uses_go_history(project))
