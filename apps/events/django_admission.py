"""Fence one project's Django admission before any future runtime handoff."""

import os
from dataclasses import dataclass
from uuid import UUID

from django.db import connection, transaction
from django.db.models import Count, Q
from rest_framework.exceptions import APIException

from apps.events.delivery_plane import require_django_delivery
from apps.webhooks.models import Account, Event, Project


class DjangoAdmissionFrozen(APIException):
    status_code = 409
    default_code = "DJANGO_ADMISSION_FROZEN"
    default_detail = "New deliveries are temporarily paused for this project."


class GoAdmissionPending(APIException):
    status_code = 503
    default_code = "GO_AUTHORITY_PENDING"
    default_detail = "Production delivery provisioning is pending. Retry shortly."
    wait = 30


def production_fleet_requires_go_admission():
    # The existing production-only service identity is the safety boundary.
    # Misconfigured production authority must never fall back to legacy writes.
    return os.environ.get("HOOKSTRIDE_GO_FLEET_WORKER_LOGIN") == "hookstride_prod_go_worker"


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
    if production_fleet_requires_go_admission():
        raise GoAdmissionPending()


def _require_admission_guards():
    """Hold table locks so an operator cannot remove a guard mid-handoff."""
    if connection.vendor != "postgresql":
        raise AdmissionFreezeConflict("A database with the admission trigger is required.")
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL synchronous_commit = on")
        cursor.execute("SHOW session_replication_role")
        if cursor.fetchone() != ("origin",):
            raise AdmissionFreezeConflict("The admission connection must enforce triggers.")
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
    _require_admission_guards()
    # Do not take a workspace lock here: old intake can hold it while waiting
    # for the project row. Its transaction retains the project lock until commit.
    project = (
        Project.objects.select_for_update(of=("self",), no_key=True)
        .filter(
            pk=project_id, account_id=workspace_id, is_active=True, account__is_active=True,
            environment=Project.Environment.PRODUCTION,
        )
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


def _locked_workspace_scope(workspace_id, project_ids, epoch):
    """Require an exact reserved scope, including all active workspace projects."""
    if not isinstance(epoch, UUID) or not epoch.int:
        raise AdmissionFreezeConflict("A nonzero handoff epoch is required.")
    try:
        scope = frozenset(UUID(str(project_id)) for project_id in project_ids)
    except (TypeError, ValueError):
        raise AdmissionFreezeConflict("Invalid workspace handoff scope.") from None
    if not 0 < len(scope) <= 200:
        raise AdmissionFreezeConflict("Expected between 1 and 200 active projects.")
    _require_admission_guards()
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '3s'")
        cursor.execute("SET LOCAL statement_timeout = '15s'")
    # Match ordinary admission: workspace lock before project locks. The
    # account lock serializes supported project creation and billing changes.
    workspace = Account.objects.select_for_update(no_key=True).filter(
        pk=workspace_id, is_active=True,
    ).first()
    if workspace is None:
        raise AdmissionFreezeConflict("The workspace is inactive or unavailable.")
    rows = list(
        Project.objects.select_for_update(no_key=True).filter(
            account_id=workspace_id,
        ).order_by("pk").only("is_active", "environment", "django_admission_epoch")
    )
    # Testing has separate accounting and delivery authority. Historical
    # Testing records with an ambiguous Production handoff must be reconciled,
    # not silently discarded; never freeze or drain an ordinary Testing row.
    if any(
        row.environment != Project.Environment.PRODUCTION and row.django_admission_epoch
        for row in rows
    ):
        raise AdmissionFreezeConflict("A non-Production project has a legacy admission fence.")
    projects = [row for row in rows if row.environment == Project.Environment.PRODUCTION]
    if {project.pk for project in projects if project.is_active} != scope:
        raise AdmissionFreezeConflict("Active project scope changed before the handoff.")
    for project in projects:
        require_django_delivery(project.pk)
        if project.django_admission_epoch not in (None, epoch):
            raise AdmissionFreezeConflict("A project belongs to a different handoff.")
    return projects


@transaction.atomic(durable=True)
def freeze_workspace_admission(*, workspace_id, project_ids, epoch):
    """Fence the whole reserved scope and its archived siblings atomically.

    Call only after a durable handoff intent and target preparation exist.
    This is irreversible by design: it does not grant Go ownership.
    """
    projects = _locked_workspace_scope(workspace_id, project_ids, epoch)
    for project in projects:
        if project.django_admission_epoch is None:
            project.django_admission_epoch = epoch
            project.save(update_fields=["django_admission_epoch"])


@dataclass(frozen=True)
class DjangoDrainEvidence:
    pending: int
    delivering: int
    retained_leases: int
    unknown_status: int

    @property
    def drained(self):
        return not (self.pending or self.delivering or self.retained_leases or self.unknown_status)


@transaction.atomic(durable=True)
def read_workspace_drain(*, workspace_id, project_ids, epoch):
    """Verify a committed freeze and report outstanding Django work.

    Include inactive projects: a deactivated sibling may retain a worker
    lease or queued work. An expired lease is not proof of a completed send.
    The admission epoch is irreversible, so terminal events cannot reopen.
    The final activation transaction must still revalidate target authority,
    quota, retained receipts and workspace scope; this is not an activation.
    """
    projects = _locked_workspace_scope(workspace_id, project_ids, epoch)
    if any(project.django_admission_epoch != epoch for project in projects):
        raise AdmissionFreezeConflict("Every workspace project must be frozen before draining.")
    return _workspace_drain_counts(workspace_id)


def _workspace_drain_counts(workspace_id):
    counts = Event.objects.filter(
        endpoint__project__account_id=workspace_id,
        endpoint__project__environment=Project.Environment.PRODUCTION,
    ).aggregate(
        pending=Count("pk", filter=Q(status=Event.Status.PENDING)),
        delivering=Count("pk", filter=Q(status=Event.Status.DELIVERING)),
        retained_leases=Count(
            "pk", filter=Q(delivery_lease_id__isnull=False) | Q(delivery_lease_until__isnull=False),
        ),
        unknown_status=Count("pk", filter=~Q(status__in=Event.Status.values)),
    )
    return DjangoDrainEvidence(**counts)
