"""Fence one project's Django admission before any future runtime handoff."""

from uuid import UUID

from django.db import connection, transaction
from rest_framework.exceptions import APIException

from apps.events.delivery_plane import require_django_delivery
from apps.webhooks.models import Project


class DjangoAdmissionFrozen(APIException):
    status_code = 409
    default_code = "DJANGO_ADMISSION_FROZEN"
    default_detail = "New deliveries are temporarily paused for this project."


class AdmissionFreezeConflict(ValueError):
    """An inactive or already owned project cannot start a different handoff."""


def require_unfrozen_django_admission(project_id):
    """Check under the same row lock used by the quota transaction and freeze."""
    if not connection.in_atomic_block:
        raise RuntimeError("Admission requires the surrounding quota transaction.")
    row = Project.objects.select_for_update(no_key=True).only("django_admission_epoch").get(
        pk=project_id,
    )
    if row.django_admission_epoch is not None:
        raise DjangoAdmissionFrozen()


@transaction.atomic(durable=True)
def freeze_django_admission(*, workspace_id, project_id, epoch: UUID):
    """Wait for old admissions to finish, then persist one specific freeze epoch.

    This does not transfer ownership or open another intake path. There is no
    public caller; a future handoff must separately prove drain and metering.
    """
    if connection.vendor != "postgresql":
        raise AdmissionFreezeConflict("A database with the admission trigger is required.")
    if not isinstance(epoch, UUID) or not epoch.int:
        raise AdmissionFreezeConflict("A nonzero handoff epoch is required.")
    require_django_delivery(project_id)
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL synchronous_commit = on")
        # Keep ordinary metering compatible, but don't claim a safe handoff
        # if an operator removed or disabled the deployed database guard.
        cursor.execute("LOCK TABLE webhooks_usagemonthly IN ROW EXCLUSIVE MODE")
        cursor.execute("LOCK TABLE webhooks_event IN ROW EXCLUSIVE MODE")
        cursor.execute("LOCK TABLE webhooks_endpoint IN ROW EXCLUSIVE MODE")
        cursor.execute("LOCK TABLE webhooks_project IN ROW EXCLUSIVE MODE")
        cursor.execute(
            """SELECT EXISTS (
                   SELECT 1 FROM pg_trigger
                   WHERE tgrelid = 'webhooks_usagemonthly'::regclass
                     AND tgname = 'hookstride_django_admission_guard'
                     AND tgfoid = to_regprocedure('hookstride_django_admission_guard()')
                     AND tgenabled IN ('O', 'A')
               ) AND EXISTS (
                   SELECT 1 FROM pg_trigger
                   WHERE tgrelid = 'webhooks_project'::regclass
                     AND tgname = 'hookstride_django_admission_epoch_guard'
                     AND tgfoid = to_regprocedure('hookstride_django_admission_epoch_guard()')
                     AND tgenabled IN ('O', 'A')
               ) AND EXISTS (
                   SELECT 1 FROM pg_trigger
                   WHERE tgrelid = 'webhooks_endpoint'::regclass
                     AND tgname = 'hookstride_endpoint_scope_guard'
                     AND tgfoid = to_regprocedure('hookstride_endpoint_scope_guard()')
                     AND tgenabled IN ('O', 'A')
               ) AND EXISTS (
                   SELECT 1 FROM pg_trigger
                   WHERE tgrelid = 'webhooks_event'::regclass
                     AND tgname = 'hookstride_django_event_admission_guard'
                     AND tgfoid = to_regprocedure('hookstride_django_event_admission_guard()')
                     AND tgconstraint <> 0 AND tgdeferrable AND tginitdeferred
                     AND tgenabled IN ('O', 'A')
               )"""
        )
        if not cursor.fetchone()[0]:
            raise AdmissionFreezeConflict("The PostgreSQL admission guard is not enabled.")
    # Do not take a workspace lock here: old intake can hold it while waiting
    # for the project row. Its transaction retains the project lock until commit.
    project = (
        Project.objects.select_for_update(of=("self",), no_key=True)
        .filter(pk=project_id, account_id=workspace_id, is_active=True, account__is_active=True)
        .only("django_admission_epoch")
        .first()
    )
    if project is None:
        raise AdmissionFreezeConflict("The project is not active in this workspace.")
    if project.django_admission_epoch is not None:
        if project.django_admission_epoch != epoch:
            raise AdmissionFreezeConflict("The project already has an admission freeze.")
        return
    project.django_admission_epoch = epoch
    project.save(update_fields=["django_admission_epoch"])
