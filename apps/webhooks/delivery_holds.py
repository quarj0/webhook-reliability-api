"""Shared Django-only delivery selection gate; no hold-writing public API."""

from django.db import connection
from django.db.models import Exists, OuterRef

from .models import DjangoDeliveryHold, Event


def without_runtime_holds(events):
    return events.filter(
        ~Exists(DjangoDeliveryHold.objects.filter(
            workspace_id=OuterRef("endpoint__project__account_id"),
        )),
        ~Exists(DjangoDeliveryHold.objects.filter(endpoint_id=OuterRef("endpoint_id"))),
    )


def acquire_runtime_hold_scope(event_id):
    """Lock shared workspace/destination fences before taking a fresh claim snapshot.

    PostgreSQL hold publication takes the matching exclusive transaction lock.
    Different claims can proceed concurrently; no account-wide row lock is added.
    """
    scope = Event.objects.filter(pk=event_id).values_list(
        "endpoint__project__account_id", "endpoint_id",
    ).first()
    if scope is not None and connection.vendor == "postgresql":
        workspace_id, endpoint_id = scope
        with connection.cursor() as cursor:
            for key in (
                f"hookstride:django-delivery-hold:workspace:{workspace_id}",
                f"hookstride:django-delivery-hold:endpoint:{endpoint_id}",
            ):
                cursor.execute(
                    "SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", [key],
                )
    return scope
