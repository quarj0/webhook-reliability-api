"""Supply an already-verified message to the local preview queue only."""

from django.db import transaction

from apps.ingress.local_forwarding import enqueue_verified_message
from apps.ingress.models import IncomingMessage


@transaction.atomic
def enqueue_preview(source, number, extra=""):
    message, created = IncomingMessage.objects.get_or_create(
        source=source, external_id=str(number),
        defaults={
            "event_type": "test.created", "content_hash": "0" * 64,
            "payload": {"id": str(number), "type": "test.created", "data": extra},
        },
    )
    if created:
        enqueue_verified_message(message)
    return message
