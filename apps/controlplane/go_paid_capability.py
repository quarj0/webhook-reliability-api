"""Inspect paid Go metering evidence. This must never authorize a cutover."""

from dataclasses import dataclass
from datetime import UTC

from django.utils import timezone
from psycopg.pq import TransactionStatus

from apps.billing.go_escrow import GoEscrowConflict
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.workspace_entitlements import active_paid_subscriptions
from apps.webhooks.models import Project


@dataclass(frozen=True)
class PaidGoEvidence:
    """A point-in-time observation, not an admission or delivery capability."""

    metering_grant_verified: bool
    go_project_config_current: bool
    grant_has_remaining_capacity: bool
    django_admission_fence_verified: bool = False
    capable_workers_verified: bool = False
    ready_to_activate: bool = False


def inspect_paid_go_project(target, *, workspace_id, allocation_id, project_id):
    """Verify an already-provisioned grant without reserving, binding or refreshing it."""
    now = timezone.now().astimezone(UTC)
    allocation = WorkspaceGoAllocation.objects.filter(
        pk=allocation_id,
        workspace_id=workspace_id,
        month=now.date().replace(day=1),
        expires_at__gt=now,
        target_id__isnull=False,
        consumed__isnull=True,
        refund_seal_requested_at__isnull=True,
    ).first()
    if (
        allocation is None
        or str(project_id) not in allocation.project_ids
        or not Project.objects.filter(
            pk=project_id, account_id=workspace_id, is_active=True, account__is_active=True,
        ).exists()
        or not active_paid_subscriptions(workspace_id, now=now).filter(
            pk=allocation.subscription_id, plan_code=allocation.source,
        ).exists()
    ):
        raise GoEscrowConflict("No current paid allocation for this workspace project.")
    if target.info.transaction_status != TransactionStatus.IDLE:
        raise GoEscrowConflict("A fresh Go connection is required for the read-only check.")

    with target.transaction():
        target.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        target.execute("SET LOCAL statement_timeout = '5s'")
        row = target.execute(
            """SELECT auth.id, g.allocation_id, g.allocation_epoch, g.allocated,
                      g.expires_at, p.active AND p.config_expires_at > clock_timestamp(),
                      g.consumed < g.allocated
               FROM hookstride_data.workspace_escrow_authority auth
               JOIN hookstride_data.workspace_intake_grants g
                 ON g.workspace_id = %s AND g.month = %s
               JOIN hookstride_data.workspace_intake_grant_projects allowed
                 ON allowed.allocation_id = g.allocation_id AND allowed.project_id = %s
               JOIN hookstride_data.workspace_intake_projects b
                 ON b.project_id = allowed.project_id AND b.workspace_id = g.workspace_id
               JOIN hookstride_data.projects p ON p.id = b.project_id
               WHERE auth.singleton AND p.config_expires_at IS NOT NULL
                 AND g.sealed_at IS NULL AND g.expires_at > clock_timestamp()""",
            (workspace_id, allocation.month, project_id),
        ).fetchone()

    if row is None or row[:5] != (
        allocation.target_id,
        allocation.pk,
        allocation.epoch,
        allocation.units,
        allocation.expires_at,
    ):
        raise GoEscrowConflict("The Go database does not have the matching current project grant.")

    return PaidGoEvidence(
        metering_grant_verified=True,
        go_project_config_current=bool(row[5]),
        grant_has_remaining_capacity=bool(row[6]),
    )
