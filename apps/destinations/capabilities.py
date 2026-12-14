"""Only advertise atomic contract creation where the delivery runtime uses it."""

from django.conf import settings

from apps.events.go_history import uses_go_history


def go_destination_payload_available(project):
    return (
        settings.WEBHOOK_INGRESS_ENABLED
        and settings.GO_PAYLOAD_CONTRACTS_ENABLED
        and uses_go_history(project)
    )


def atomic_destination_contract_available(project):
    return go_destination_payload_available(project)
