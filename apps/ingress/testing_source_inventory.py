"""Dormant persisted Testing source metadata operations; no HTTP routes."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from apps.ingress.models import IncomingSource
from apps.ingress.testing_commissioning import TestingCommissioningDenied, _authority


class TestingSourceRevisionConflict(Exception):
    """The caller's previously read source state has since changed."""


@dataclass(frozen=True, slots=True)
class TestingSourceMetadata:
    id: UUID
    name: str
    provider: str
    is_active: bool
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class TestingSourceInventory:
    project_id: UUID
    sources: tuple[TestingSourceMetadata, ...]
    next_after: UUID | None
    environment: str = "testing"


_FIELDS = ("id", "name", "provider", "is_active", "updated_at")


def _sources(actor, project_id, expected_deployment_id):
    if not actor.is_authenticated or not actor.is_active or actor.pk is None:
        raise TestingCommissioningDenied
    _, _, binding = _authority(actor.pk, project_id)
    if (
        not isinstance(expected_deployment_id, UUID)
        or binding.deployment_id != expected_deployment_id
    ):
        raise TestingCommissioningDenied
    return IncomingSource.objects.filter(
        project_id=binding.project_id,
        project__environment="testing",
    ), binding


@transaction.atomic
def read_testing_source_inventory(
    actor, *, project_id: UUID, expected_deployment_id: UUID, after: UUID | None = None,
    page_size: int = 50,
) -> TestingSourceInventory:
    """Fetch a real DB snapshot, never a Production/sandbox fallback or credentials."""
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ValueError("Invalid Testing source page size.")
    if after is not None and not isinstance(after, UUID):
        raise ValueError("Invalid Testing source cursor.")
    sources, binding = _sources(actor, project_id, expected_deployment_id)
    if after is not None:
        sources = sources.filter(pk__gt=after)
    rows = list(sources.order_by("pk").values(*_FIELDS)[:page_size + 1])
    if binding.expires_at <= timezone.now():
        raise TestingCommissioningDenied
    visible = tuple(TestingSourceMetadata(**row) for row in rows[:page_size])
    return TestingSourceInventory(
        project_id=project_id, sources=visible,
        next_after=visible[-1].id if len(rows) > page_size else None,
    )


@transaction.atomic
def rename_testing_source(
    actor, *, project_id: UUID, source_id: UUID, expected_deployment_id: UUID,
    expected_updated_at: datetime, name: str,
) -> TestingSourceMetadata:
    """Change only display name under the current Testing scope and exact revision."""
    if (
        not isinstance(expected_updated_at, datetime) or timezone.is_naive(expected_updated_at)
        or not isinstance(name, str) or not 1 <= len(name.strip()) <= 120
        or any(ord(char) < 32 or ord(char) == 127 for char in name.strip())
    ):
        raise ValueError("Invalid Testing source name or revision.")
    name = name.strip()
    sources, binding = _sources(actor, project_id, expected_deployment_id)
    source = sources.filter(pk=source_id)
    previous = source.select_for_update(of=("self",)).values(*_FIELDS).first()
    if previous is None or binding.expires_at <= timezone.now():
        raise TestingCommissioningDenied
    if previous["updated_at"] != expected_updated_at:
        raise TestingSourceRevisionConflict
    if previous["name"] != name:
        updated_at = max(timezone.now(), expected_updated_at + timedelta(microseconds=1))
        source.update(name=name, updated_at=updated_at)
        previous.update(name=name, updated_at=updated_at)
    return TestingSourceMetadata(**previous)
