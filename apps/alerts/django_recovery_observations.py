"""Dormant Django-only receiver outcome producer, not a consumer or public capability."""

from datetime import timedelta

from django.conf import settings
from django.db import transaction

from apps.webhooks.models import Endpoint

from .models import (
    DjangoDestinationRecoveryNotice,
    DjangoDestinationRecoveryState,
    DjangoRecoveryAuthority,
)

RECENT_UNAVAILABLE_WINDOW = timedelta(minutes=5)
UNAVAILABLE_THRESHOLD = 2


def owns_django_recovery_feed(project_id):
    # A separately routed Go ingress must never produce overlapping Django notices.
    return str(project_id) not in {
        settings.GO_DASHBOARD_PROJECT_ID.lower(), settings.GO_DELIVERY_PROJECT_ID.lower(),
    }


def collection_generation(project_id):
    """Capture the enrolled generation before sending, without holding DB locks."""
    if not owns_django_recovery_feed(project_id):
        return None
    return DjangoRecoveryAuthority.objects.filter(
        project_id=project_id, enabled=True,
    ).values_list("generation", flat=True).first()


def record_receiver_outcome(
    *, attempt, project_id, authority_generation, destination_id,
    destination_version, observed_at, unavailable,
):
    """Fold completed wire results under one destination state lock.

    Called only inside the lease-fenced Event result transaction. An unrelated,
    late result from the previous destination configuration must not signal
    recovery for a replacement URL.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Receiver recovery observations require an atomic result write.")
    # The decision to collect must still hold after network I/O. Commencing or
    # retiring a generation must use the same row lock.
    if authority_generation is None or not owns_django_recovery_feed(project_id):
        return
    current = DjangoRecoveryAuthority.objects.select_for_update().filter(
        project_id=project_id, enabled=True, generation=authority_generation,
    ).first()
    if current is None:
        return
    # The delivery worker already holds its Event lease lock. Take only the
    # Endpoint row lock before touching recovery state, so destination editors
    # and the fold cannot pass each other. READ COMMITTED rechecks the
    # generation and active predicates after waiting for a concurrent editor.
    endpoint = (
        Endpoint.objects.select_for_update(of=("self",), no_key=True)
        .filter(
            pk=destination_id, project_id=project_id,
            updated_at=destination_version, is_active=True,
            project__is_active=True, project__account__is_active=True,
        )
        .only("pk")
        .first()
    )
    if endpoint is None:
        return
    state, _ = DjangoDestinationRecoveryState.objects.select_for_update().get_or_create(
        destination_id=destination_id,
        defaults={
            "destination_version": destination_version,
            "authority_generation": authority_generation,
        },
    )
    if state.authority_generation != authority_generation:
        state.authority_generation = authority_generation
        state.latest_result_at = None
        state.outage_open = False
        state.recent_unavailable = 0
    if state.destination_version > destination_version or (
        state.latest_result_at is not None and state.latest_result_at >= observed_at
    ):
        return
    if state.destination_version != destination_version:
        # Do not carry an outage across destination edits.
        state.destination_version = destination_version
        state.outage_open = False
        state.recent_unavailable = 0
    kind = None
    if unavailable:
        if not state.outage_open:
            if (state.latest_result_at is None
                    or observed_at - state.latest_result_at > RECENT_UNAVAILABLE_WINDOW):
                state.recent_unavailable = 0
            state.recent_unavailable += 1
            if state.recent_unavailable >= UNAVAILABLE_THRESHOLD:
                state.outage_open = True
                kind = DjangoDestinationRecoveryNotice.Kind.DESTINATION_UNAVAILABLE
    else:
        if state.outage_open:
            kind = DjangoDestinationRecoveryNotice.Kind.DELIVERY_RECOVERED
        state.outage_open = False
        state.recent_unavailable = 0
    state.latest_result_at = observed_at
    state.save(update_fields=[
        "destination_version", "authority_generation", "latest_result_at",
        "outage_open", "recent_unavailable",
    ])
    if kind is not None:
        DjangoDestinationRecoveryNotice.objects.create(
            destination_id=destination_id, destination_version=destination_version,
            authority_generation=authority_generation,
            observed_at=observed_at, attempt=attempt, kind=kind,
        )
