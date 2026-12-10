"""Read-only preflight for a prepared, dormant Go Shopify handoff.

Checks snapshots on both databases. This is a diagnostic, not a lock,
activation token, authorization decision, or proof that delivery is live.
"""
from dataclasses import dataclass
from datetime import UTC
from uuid import UUID

from django.core.exceptions import FieldError
from django.db import DatabaseError, connection, transaction
from django.utils import timezone
from psycopg import Error
from psycopg.pq import TransactionStatus

from apps.billing.models import WorkspaceGoAllocation
from apps.billing.workspace_entitlements import active_paid_subscriptions
from apps.webhooks.models import Project


@dataclass(frozen=True)
class HandoffEvidence:
    django_fence_observed: bool
    dormant_go_authority_observed: bool


_DJANGO_GUARDS = """
SELECT count(*) = 2 FROM pg_trigger
WHERE tgenabled IN ('O', 'A') AND (
    (tgrelid = 'webhooks_usagemonthly'::regclass
     AND tgname = 'hookstride_django_admission_guard'
     AND tgfoid = to_regprocedure('hookstride_django_admission_guard()'))
    OR (tgrelid = 'webhooks_event'::regclass
        AND tgname = 'hookstride_django_event_admission_guard'
        AND tgfoid = to_regprocedure('hookstride_django_event_admission_guard()')
        AND tgconstraint <> 0)
)
"""

_GO_PREPARED = """
SELECT EXISTS (
    SELECT 1 FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_escrow_authority t ON t.singleton
    JOIN hookstride_data.managed_inbound_authority a ON a.project_id = p.id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
    JOIN hookstride_data.workspace_intake_grants g ON g.workspace_id = b.workspace_id
    JOIN hookstride_data.workspace_intake_grant_projects gp
      ON gp.project_id = p.id AND gp.allocation_id = g.allocation_id
    JOIN pg_roles w ON w.oid = p.delivery_authority_login
    WHERE p.id = %(project)s AND b.workspace_id = %(workspace)s AND t.id = %(target)s
      AND NOT p.active AND p.config_generation = 0 AND p.monthly_limit = 0
      AND p.paid_pending_allocation_id = g.allocation_id
      AND p.paid_pending_allocation_epoch = g.allocation_epoch
      AND a.prepared_allocation_id = g.allocation_id
      AND p.delivery_authority_allocation_id = g.allocation_id
      AND p.delivery_authority_grant_epoch = g.allocation_epoch
      AND p.delivery_authority_handoff_epoch = %(handoff)s
      AND w.rolname = %(worker)s AND w.rolcanlogin AND NOT w.rolsuper
      AND NOT has_any_column_privilege(w.oid, 'hookstride_data.projects', 'INSERT,UPDATE')
      AND g.month = date_trunc('month', statement_timestamp() AT TIME ZONE 'UTC')::date
      AND g.allocation_id = %(allocation)s AND g.allocation_epoch = %(grant_epoch)s
      AND g.allocated = %(units)s AND g.expires_at = %(expiry)s
      AND p.config_expires_at = g.expires_at AND a.expires_at = g.expires_at
      AND g.sealed_at IS NULL AND g.consumed < g.allocated
      AND g.expires_at > statement_timestamp()
      AND EXISTS (
          SELECT 1 FROM pg_catalog.pg_constraint
          WHERE conrelid = 'hookstride_data.projects'::regclass
            AND conname = 'projects_paid_pending_inert' AND contype = 'c' AND convalidated
      )
      AND EXISTS (
          SELECT 1 FROM pg_catalog.pg_trigger
          WHERE tgrelid = 'hookstride_data.delivery_outbox'::regclass
            AND tgname = 'outbox_delivery_claim_login' AND tgenabled IN ('O', 'A')
            AND tgfoid = to_regprocedure('hookstride_data.check_delivery_claim_login()')
      )
      AND NOT EXISTS (
          SELECT 1 FROM hookstride_data.delivery_outbox
          WHERE scope_project = p.id AND lease_token IS NOT NULL
      )
)
"""


def _django_fence(*, workspace, project, handoff, allocation):
    with transaction.atomic(durable=True), connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cursor.execute("SET LOCAL statement_timeout = '5s'")
        cursor.execute(_DJANGO_GUARDS)
        if not cursor.fetchone()[0]:
            return None
        if not Project.objects.filter(
            pk=project, account_id=workspace, is_active=True,
            account__is_active=True, django_admission_epoch=handoff,
        ).exists():
            return None
        now = timezone.now().astimezone(UTC)
        row = WorkspaceGoAllocation.objects.filter(
            pk=allocation, workspace_id=workspace, target_id__isnull=False,
            month=now.date().replace(day=1), expires_at__gt=now,
            consumed__isnull=True, refund_seal_requested_at__isnull=True,
        ).first()
        if row is None or str(project) not in row.project_ids:
            return None
        if not active_paid_subscriptions(workspace, now=now).filter(
            pk=row.subscription_id, plan_code=row.source,
        ).exists():
            return None
        scoped = Project.objects.filter(
            account_id=workspace, account__is_active=True, is_active=True,
        ).values_list("id", flat=True)
        if {str(pk) for pk in scoped} != set(row.project_ids):
            return None
        return row


def observe_dormant_shopify_handoff(
    target, *, workspace_id, project_id, allocation_id, handoff_epoch, compatible_worker,
):
    """Return scoped evidence or a closed result; never write either database."""
    if connection.vendor != "postgresql" or connection.in_atomic_block or (
        target.info.transaction_status != TransactionStatus.IDLE
    ):
        return HandoffEvidence(False, False)
    try:
        workspace, project, allocation, handoff = (
            UUID(str(val)) for val in (workspace_id, project_id, allocation_id, handoff_epoch)
        )
    except (ValueError, TypeError):
        return HandoffEvidence(False, False)
    if not all(val.int for val in (workspace, project, allocation, handoff)):
        return HandoffEvidence(False, False)
    if (not isinstance(compatible_worker, str) or not compatible_worker
            or len(compatible_worker) > 63 or "\x00" in compatible_worker):
        return HandoffEvidence(False, False)

    try:
        row = _django_fence(
            workspace=workspace, project=project, handoff=handoff, allocation=allocation,
        )
    except (DatabaseError, FieldError):
        return HandoffEvidence(False, False)
    if row is None:
        return HandoffEvidence(False, False)

    try:
        with target.transaction(), target.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = '5s'")
            cursor.execute(_GO_PREPARED, {
                "workspace": workspace, "project": project, "allocation": allocation,
                "target": row.target_id, "handoff": handoff, "worker": compatible_worker,
                "grant_epoch": row.epoch, "units": row.units, "expiry": row.expires_at,
            })
            prepared = cursor.fetchone()[0] is True
    except Error:
        return HandoffEvidence(True, False)
    return HandoffEvidence(True, prepared)
