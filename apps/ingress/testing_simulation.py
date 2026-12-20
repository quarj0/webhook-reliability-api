"""Dormant database-only Testing simulation: no payload, credentials, URLs or network calls."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from apps.ingress.models import TestingSimulationReceipt
from apps.ingress.testing_commissioning import TestingCommissioningDenied, _authority

RETENTION = timedelta(hours=48)
MAX_RETAINED_PER_PROJECT = 250
MAX_READ_PAGE = 50


class TestingSimulationLimitReached(Exception):
    """The Testing allowance is exhausted; Production allowance is unaffected."""


@dataclass(frozen=True, slots=True)
class SimulationReceipt:
    id: UUID
    submitted_at: datetime
    expires_at: datetime
    status: str = "simulated"


def _check_binding(actor, project_id, expected_deployment_id):
    if (
        not actor.is_authenticated or actor.pk is None
        or not isinstance(project_id, UUID) or not isinstance(expected_deployment_id, UUID)
    ):
        raise TestingCommissioningDenied
    _, _, binding = _authority(actor.pk, project_id)
    if binding.deployment_id != expected_deployment_id:
        raise TestingCommissioningDenied
    return binding


def _active_clock(binding):
    now = timezone.now()
    if binding.expires_at <= now:
        raise TestingCommissioningDenied
    return now


def _receipt(row):
    return SimulationReceipt(row.id, row.submitted_at, row.expires_at)


@transaction.atomic
def submit_testing_simulation(actor, *, project_id, expected_deployment_id, request_id):
    """Persist a no-network simulation under the same locked workspace/project/grant."""
    if not isinstance(request_id, UUID):
        raise ValueError("A typed request identifier is required.")
    binding = _check_binding(actor, project_id, expected_deployment_id)
    now = _active_clock(binding)
    visible = TestingSimulationReceipt.objects.filter(binding=binding, expires_at__gt=now)
    prior = visible.filter(request_id=request_id).first()
    if prior is not None:
        return _receipt(prior)
    if visible.count() >= MAX_RETAINED_PER_PROJECT:
        raise TestingSimulationLimitReached
    # Reclaim all expired Testing rows under the same project lock.
    # Expired keys do not extend retention on reads or duplicate submissions.
    # A key can identify a new simulation only after its original 48-hour window.
    TestingSimulationReceipt.objects.filter(
        binding=binding, expires_at__lte=now,
    ).delete()
    return _receipt(TestingSimulationReceipt.objects.create(
        binding=binding, request_id=request_id, submitted_at=now, expires_at=now + RETENTION,
    ))


@transaction.atomic
def read_testing_simulations(actor, *, project_id, expected_deployment_id, after=None):
    """Return bounded metadata; an expired receipt cannot be used as a cursor."""
    binding = _check_binding(actor, project_id, expected_deployment_id)
    now = _active_clock(binding)
    visible = TestingSimulationReceipt.objects.filter(binding=binding, expires_at__gt=now)
    if after is not None:
        if not isinstance(after, UUID) or not visible.filter(id=after).exists():
            raise TestingCommissioningDenied
        visible = visible.filter(id__gt=after)
    rows = list(visible.order_by("id")[:MAX_READ_PAGE + 1])
    page = tuple(_receipt(row) for row in rows[:MAX_READ_PAGE])
    return page, page[-1].id if len(rows) > MAX_READ_PAGE else None
