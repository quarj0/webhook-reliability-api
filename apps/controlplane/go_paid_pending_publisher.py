"""Prepare a paid Go publisher target without enabling admission or delivery."""

from datetime import UTC
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from apps.billing.go_escrow import (
    GoEscrowConflict,
    _lock_target_workspace,
    _target_identity,
    allocation_plan_current,
    prepare_managed_inbound_project,
    provision,
    reserve_remaining_free,
    reserve_remaining_paid,
)
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.workspace_entitlements import active_paid_subscriptions, lock_workspace
from apps.webhooks.models import Project


def _require_dormant_guard(cursor):
    cursor.execute(
        """SELECT EXISTS (
               SELECT 1 FROM pg_catalog.pg_constraint
               WHERE conrelid = 'hookstride_data.projects'::regclass
                 AND conname = 'projects_paid_pending_inert'
                 AND contype = 'c' AND convalidated
           )"""
    )
    if not cursor.fetchone()[0]:
        raise GoEscrowConflict("The dormant project database guard is not installed.")


def publish_inactive_paid_project_shells(target, *, workspace_id, allocation_id, project_ids=None):
    """Publish only dormant metadata from a durable paid Django reservation.

    The standalone PostgreSQL guard must be installed before invoking this primitive.
    """
    workspace_id = UUID(str(workspace_id))
    allocation_id = UUID(str(allocation_id))
    target_id = _target_identity(target)
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        cursor.execute("LOCK TABLE hookstride_data.projects IN ROW EXCLUSIVE MODE")
        _require_dormant_guard(cursor)
        with transaction.atomic(durable=True):
            lock_workspace(workspace_id)
            now = timezone.now().astimezone(UTC)
            allocation = WorkspaceGoAllocation.objects.filter(
                pk=allocation_id, workspace_id=workspace_id,
                month=now.date().replace(day=1), expires_at__gt=now,
                consumed__isnull=True, refund_seal_requested_at__isnull=True,
            ).first()
            if (
                allocation is None
                or allocation.target_id not in (None, target_id)
                or not allocation_plan_current(allocation, now)
            ):
                raise GoEscrowConflict("No current paid reservation for this publisher target.")
            active = {
                str(project_id) for project_id in Project.objects.filter(
                    account_id=workspace_id, account__is_active=True, is_active=True,
                    environment=Project.Environment.PRODUCTION,
                ).values_list("pk", flat=True)
            }
            if not 0 < len(active) <= 200 or active != set(allocation.project_ids):
                raise GoEscrowConflict("The workspace does not match the reserved project scope.")

            # A scope expansion may publish only the new exact subset, while
            # the full committed reservation still matches the workspace.
            selected = active if project_ids is None else {str(pk) for pk in project_ids}
            if not selected or not selected <= active:
                raise GoEscrowConflict("Invalid pending project publication scope.")
            identity = (allocation.pk, allocation.epoch, allocation.expires_at)
            for project_id in sorted(selected):
                cursor.execute(
                    """INSERT INTO hookstride_data.projects
                         (id, active, monthly_limit, config_expires_at,
                          paid_pending_allocation_id, paid_pending_allocation_epoch)
                       VALUES (%s, false, 0, %s, %s, %s)
                       ON CONFLICT (id) DO NOTHING""",
                    (project_id, allocation.expires_at, allocation.pk, allocation.epoch),
                )
                cursor.execute(
                    """SELECT paid_pending_allocation_id, paid_pending_allocation_epoch,
                              config_expires_at
                       FROM hookstride_data.projects
                       WHERE id = %s AND NOT active AND monthly_limit = 0
                         AND environment='production'
                         AND config_generation = 0 AND config_expires_at > clock_timestamp()
                       FOR UPDATE""",
                    (project_id,),
                )
                if cursor.fetchone() == identity:
                    continue
                # Fleet discovery can precede a customer's paid reservation.
                # Adopt only the exact never-published sentinel, after locking
                # its row. FK inserts cannot race the following empty check.
                cursor.execute(
                    """SELECT 1 FROM hookstride_data.projects p
                       WHERE p.id = %s AND NOT p.active AND p.monthly_limit = 0
                         AND p.environment='production' AND p.config_generation = 0
                         AND p.config_expires_at = TIMESTAMPTZ '1970-01-01 00:00:00+00'
                         AND p.paid_pending_allocation_id IS NULL
                         AND p.paid_pending_allocation_epoch IS NULL
                         AND to_jsonb(p)->>'delivery_authority_login' IS NULL
                         AND to_jsonb(p)->>'delivery_publisher_login' IS NULL
                         AND to_jsonb(p)->>'delivery_authority_handoff_epoch' IS NULL
                         AND COALESCE((to_jsonb(p)->>'delivery_authority_epoch')::bigint, 0) = 0
                       FOR UPDATE""",
                    (project_id,),
                )
                if cursor.fetchone() is None:
                    raise GoEscrowConflict("The target already has different project ownership.")
                cursor.execute(
                    """SELECT EXISTS (
                           SELECT 1 FROM hookstride_data.api_keys WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.dashboard_read_keys
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.destinations
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.monthly_usage
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.acceptance_receipts
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.events
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.inbound_source_configs
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.inbound_receipts
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.managed_inbound_authority
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.workspace_intake_projects
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.workspace_intake_grant_projects
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.project_request_windows
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.project_request_buckets
                               WHERE project_id = %(id)s
                           UNION ALL SELECT 1 FROM hookstride_data.recovery_notice_sequences
                               WHERE project_id = %(id)s
                       )""",
                    {"id": project_id},
                )
                if cursor.fetchone()[0]:
                    raise GoEscrowConflict("The fleet preparation shell already has runtime state.")
                cursor.execute(
                    """UPDATE hookstride_data.projects
                       SET paid_pending_allocation_id = %s,
                           paid_pending_allocation_epoch = %s,
                           config_expires_at = %s
                       WHERE id = %s""",
                    (*identity, project_id),
                )

            if allocation.target_id is None:
                allocation.target_id = target_id
                allocation.save(update_fields=["target_id"])


def prepare_paid_workspace(target, *, workspace_id, expected_target_id):
    """Retryable preparation only: reserve, publish shells, grant, mark inbound.

    No public intake is opened and Django is not frozen. The caller explicitly
    authorizes a reservation that holds paid credits. A partial failure retains
    the reservation for retry or the existing seal/reconcile procedure.
    """
    expected = UUID(str(expected_target_id))
    if _target_identity(target) != expected:
        raise GoEscrowConflict("Go target identity does not match.")
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET LOCAL statement_timeout = '5s'")
        _require_dormant_guard(cursor)
    reserve = (
        reserve_remaining_paid if active_paid_subscriptions(workspace_id).exists()
        else reserve_remaining_free
    )
    allocation = reserve(workspace_id=workspace_id, target_id=expected)
    scope = {"workspace_id": allocation.workspace_id, "allocation_id": allocation.pk}
    publish_inactive_paid_project_shells(target, **scope)
    provision(target, **scope)
    for project_id in allocation.project_ids:
        prepare_managed_inbound_project(
            target, **scope, project_id=UUID(project_id), allow_existing=True,
        )
    return allocation
