"""Shared Django-only delivery selection gate; no hold-writing public API."""

from django.db.models import Exists, OuterRef

from .models import DjangoDeliveryHold


def without_runtime_holds(events):
    return events.filter(
        ~Exists(DjangoDeliveryHold.objects.filter(
            workspace_id=OuterRef("endpoint__project__account_id"),
        )),
        ~Exists(DjangoDeliveryHold.objects.filter(endpoint_id=OuterRef("endpoint_id"))),
    )
