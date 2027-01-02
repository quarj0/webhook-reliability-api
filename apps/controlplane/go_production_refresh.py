"""Recurring production refresh using only the restricted publisher contract."""

from datetime import UTC
from uuid import UUID

from django.db import connection
from django.utils import timezone

from apps.billing.go_escrow import (
    GoEscrowConflict,
    _read_allocation,
    _target_identity,
    reconcile_commissioned_usage,
    reserve_commissioned_flex_extension,
    reserve_remaining_free,
    reserve_remaining_paid,
)
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.workspace_entitlements import active_paid_subscriptions
from apps.controlplane.go_fleet_commission import _record_publication
from apps.controlplane.go_production_config import (
    publish_staged_configuration,
    stage_commissioned_configuration,
)
from apps.controlplane.go_production_initial_free import activate_initial_free


def read_commissioned_binding(target, *, workspace_id, expected_target_id):
    """Discover only the exact database-attested workspace binding.

    No generic table access, caller-supplied roster, or schema-owner
    transaction is allowed. The proof does not grant any new ownership.
    """
    if connection.in_atomic_block or _target_identity(target) != expected_target_id:
        raise GoEscrowConflict("Expected a pinned publisher outside any source transaction.")
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cursor.execute("SET LOCAL statement_timeout = '5s'")
        cursor.execute(
            """SELECT handoff_epoch, allocation_id
               FROM hookstride_data.commissioned_workspace_binding(%s, %s)""",
            (workspace_id, expected_target_id),
        )
        binding = cursor.fetchone()
        if binding is None or cursor.fetchone() is not None:
            raise GoEscrowConflict("Expected one verified production workspace binding.")
        if binding == (None, None):
            return None
        if len(binding) != 2 or any(not isinstance(v, UUID) or not v.int for v in binding):
            raise GoEscrowConflict("The production workspace binding is inconsistent.")
    return binding


def refresh_commissioned_workspace(
    target, *, workspace_id, expected_target_id, delivery_key, inbound_key,
):
    """Refresh and observe owned workspaces; activate only pristine initial Free.

    Source reservations and snapshots commit before any target write. Target
    publication consumes a single-use witness and revalidates ownership.
    A crash at any transaction boundary can be retried from the durable
    source reservation and the currently bound Go grant.
    """
    workspace_id = UUID(str(workspace_id))
    expected_target_id = UUID(str(expected_target_id))
    if (
        not workspace_id.int or not expected_target_id.int
        or len(delivery_key) != 32 or len(inbound_key) != 32
    ):
        raise GoEscrowConflict("Expected a pinned workspace and both configuration keys.")
    binding = read_commissioned_binding(
        target, workspace_id=workspace_id, expected_target_id=expected_target_id,
    )
    initial = binding is None
    if initial:
        if not activate_initial_free(target, workspace_id=workspace_id,
                                     expected_target_id=expected_target_id):
            return "uncommissioned"
        binding = read_commissioned_binding(
            target, workspace_id=workspace_id, expected_target_id=expected_target_id,
        )
        if binding is None:
            raise GoEscrowConflict("Initial Free publisher did not establish a verified binding.")
    handoff_epoch, bound_allocation_id = binding
    allocation = _read_allocation(workspace_id, bound_allocation_id)
    if allocation.workspace_id != workspace_id or allocation.target_id != expected_target_id:
        raise GoEscrowConflict("The source allocation does not match the verified workspace.")
    now = timezone.now().astimezone(UTC)
    month = now.date().replace(day=1)
    context = {
        "workspace_id": workspace_id,
        "expected_target_id": expected_target_id,
        "handoff_epoch": handoff_epoch,
    }
    if allocation.expires_at <= now:
        # An expired grant must be sealed and settled before reserving the
        # following month. This works even when Go never received a committed
        # Flex increment: the snapshot uses actual metered consumption.
        if allocation.consumed is None:
            allocation = reconcile_commissioned_usage(
                target, allocation_id=allocation.pk, seal_expired=True, **context,
            )
        if allocation.month >= month:
            # The present escrow ledger supports one reservation per UTC
            # calendar month. Never silently reset a partially used grant.
            raise GoEscrowConflict("A same-month grant transition requires reconciliation.")
        reserve = (
            reserve_remaining_paid if active_paid_subscriptions(workspace_id, now=now).exists()
            else reserve_remaining_free
        )
        allocation = reserve(
            workspace_id=workspace_id, target_id=expected_target_id,
            commissioned_binding=(bound_allocation_id, handoff_epoch),
        )
    elif (
        allocation.consumed is not None or allocation.refund_seal_requested_at is not None
        or allocation.month != month
    ):
        raise GoEscrowConflict("The bound grant is not eligible for recurring refresh.")
    elif allocation.source == WorkspaceGoAllocation.Source.FLEX:
        allocation = reserve_commissioned_flex_extension(
            allocation_id=allocation.pk, **context,
        )

    # Recheck even the source-only reservation's identity before staging.
    # A current-month reservation might already exist after a failed commit.
    if allocation.workspace_id != workspace_id or allocation.target_id != expected_target_id:
        raise GoEscrowConflict("The renewed source grant does not match the workspace.")
    # Staging checks the allocation's exact project set against the frozen
    # workspace. Never attribute this snapshot to projects added afterwards.
    snapshot_at = timezone.now()
    stage = stage_commissioned_configuration(
        allocation_id=allocation.pk, delivery_key=delivery_key, inbound_key=inbound_key, **context,
    )
    publish_staged_configuration(target, allocation_id=allocation.pk, stage_id=stage, **context)
    reconcile_commissioned_usage(target, allocation_id=allocation.pk, **context)
    _record_publication(workspace_id, allocation.project_ids, handoff_epoch, snapshot_at)
    return "activated" if initial else "refreshed"
