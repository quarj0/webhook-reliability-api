"""Prepare a paid Go publisher target without enabling admission or delivery."""

from datetime import UTC
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from apps.billing.go_escrow import GoEscrowConflict, _lock_target_workspace, _target_identity
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.workspace_entitlements import active_paid_subscriptions, lock_workspace
from apps.webhooks.models import Project


def publish_inactive_paid_project_shells(target, *, workspace_id, allocation_id):
    """Publish only dormant metadata from a durable paid Django reservation.

    This has no command or runtime caller. The standalone PostgreSQL guard
    must be installed on a disposable target before invoking the primitive.
    """
    workspace_id = UUID(str(workspace_id))
    allocation_id = UUID(str(allocation_id))
    target_id = _target_identity(target)
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        cursor.execute("LOCK TABLE hookstride_data.projects IN ROW EXCLUSIVE MODE")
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
                or not active_paid_subscriptions(workspace_id, now=now).filter(
                    pk=allocation.subscription_id, plan_code=allocation.source,
                ).exists()
            ):
                raise GoEscrowConflict("No current paid reservation for this publisher target.")
            active = {
                str(project_id) for project_id in Project.objects.filter(
                    account_id=workspace_id, account__is_active=True, is_active=True,
                ).values_list("pk", flat=True)
            }
            if not 0 < len(active) <= 200 or active != set(allocation.project_ids):
                raise GoEscrowConflict("The workspace does not match the reserved project scope.")

            identity = (allocation.pk, allocation.epoch, allocation.expires_at)
            for project_id in sorted(active):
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
                         AND config_generation = 0 AND config_expires_at > clock_timestamp()
                       FOR UPDATE""",
                    (project_id,),
                )
                if cursor.fetchone() != identity:
                    raise GoEscrowConflict("The target already has different project ownership.")

            if allocation.target_id is None:
                allocation.target_id = target_id
                allocation.save(update_fields=["target_id"])
