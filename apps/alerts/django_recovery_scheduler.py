"""Private Celery entry point for a generation-specific, no-send rehearsal."""

from uuid import UUID

from celery import shared_task
from django.db import transaction

from .django_recovery_dispatch import reserve_django_recovery_poll
from .django_recovery_observations import owns_django_recovery_feed


@shared_task(ignore_result=True, name="apps.alerts.django_recovery_scheduler.rehearse")
def rehearse(project_id, generation):
    """Run only on an active explicitly enrolled Django generation.

    No Beat binding. The reservation is rolled back so the rehearsal does not
    advance the real cursor, charge included allowance or create sendable work.
    """
    try:
        project_id, generation = UUID(project_id), UUID(generation)
    except (TypeError, AttributeError, ValueError):
        return None
    if not owns_django_recovery_feed(project_id):
        return None
    with transaction.atomic():
        cursor = reserve_django_recovery_poll(project_id, expected_generation=generation)
        transaction.set_rollback(True)
        return cursor
