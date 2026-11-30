"""Only advertise atomic contract creation where the delivery runtime uses it."""

from django.conf import settings

from apps.events.delivery_plane import DjangoDeliveryDisabled, require_django_delivery
from apps.events.go_history import uses_go_history


def atomic_destination_contract_available(project):
    if not settings.WEBHOOK_INGRESS_ENABLED or uses_go_history(project):
        return False
    try:
        require_django_delivery(project.pk)
    except DjangoDeliveryDisabled:
        return False
    return True
