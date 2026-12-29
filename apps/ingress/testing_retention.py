"""Bounded physical cleanup for expired Testing-only metadata."""

from django.db import transaction
from django.utils import timezone

from apps.ingress.models import TestingSimulationReceipt, TestingWorkspaceSimulation

BATCH_SIZE = 500


def _prune_batch(model, cutoff):
    with transaction.atomic():
        queryset = model.objects.filter(expires_at__lte=cutoff)
        ids = list(queryset.select_for_update(skip_locked=True).order_by(
            "expires_at", "pk",
        ).values_list("pk", flat=True)[:BATCH_SIZE])
        count, _ = queryset.filter(pk__in=ids).delete()
        return count


def prune_testing_simulation_metadata():
    # Shared cutoff, no active-project join: expiration does not depend on
    # customers returning to a project, on membership, or on API availability.
    cutoff = timezone.now()
    return sum(
        _prune_batch(model, cutoff)
        for model in (TestingSimulationReceipt, TestingWorkspaceSimulation)
    )
