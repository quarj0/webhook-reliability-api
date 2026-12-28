"""Exact terminal cancellation of independently verified, never-activated paid Custom.

No provider operations or automatic charge/refund. Review-only same-DB
source/target authority; an existing verified refund is the input.
"""

from uuid import UUID

from django.db import connection, transaction

from apps.controlplane.models import BillingRecord, BillingRefund

from .custom_periods import _paid_terms_match
from .go_escrow import GoEscrowConflict
from .models import (
    CustomGoPeriodAllocation,
    CustomPendingCancellation,
    CustomWorkspacePeriod,
)
from .workspace_entitlements import lock_workspace


def assert_pending_cancellation(cursor, cancellation, *, finalized):
    cursor.execute(
        """SELECT public.hookstride_assert_custom_pending_cancel(
            %s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            cancellation.period_id,
            cancellation.workspace_id,
            cancellation.refund_id,
            cancellation.target_id,
            cancellation.terms_digest,
            cancellation.runtime_manifest_digest,
            cancellation.cancelled_at,
            finalized,
        ),
    )


@transaction.atomic(durable=True)
def cancel_refunded_pending_custom(*, workspace_id, period_id, target_id, refund_id):
    """One source cancellation receipt; never assume a missing target on split DB."""
    workspace_id, period_id, target_id, refund_id = map(
        UUID,
        map(str, (workspace_id, period_id, target_id, refund_id)),
    )
    if connection.vendor != "postgresql" or not target_id.int:
        raise GoEscrowConflict("Exact Custom cancellation topology unavailable.")
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='2s'")
        cursor.execute("SET LOCAL statement_timeout='5s'")
        cursor.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))",
            (f"hookstride-go-escrow:{workspace_id}",),
        )
        if cursor.fetchone() != (True,):
            raise GoEscrowConflict("Custom cancellation busy.")
        lock_workspace(workspace_id)
        period = (
            CustomWorkspacePeriod.objects.select_for_update(nowait=True)
            .filter(
                pk=period_id,
                workspace_id=workspace_id,
                starts_at__isnull=True,
                ends_at__isnull=True,
                contract__isnull=True,
                revoked_at__isnull=False,
            )
            .first()
        )
        if period is None or period.activation_digest or not _paid_terms_match(period):
            raise GoEscrowConflict(
                "Exact never-activated verified Custom purchase unavailable."
            )
        record = BillingRecord.objects.select_for_update(nowait=True).get(
            pk=period.record_id
        )
        refund = (
            BillingRefund.objects.select_for_update(nowait=True)
            .filter(
                pk=refund_id,
                billing_record=record,
                status=BillingRefund.Status.PROCESSED,
                reconciled=True,
                amount_minor=record.amount_minor,
                currency=record.currency,
            )
            .first()
        )
        if refund is None or record.status != BillingRecord.Status.REFUNDED:
            raise GoEscrowConflict(
                "Exact independently verified full refund unavailable."
            )
        existing = CustomPendingCancellation.objects.filter(
            period_id=period_id, workspace_id=workspace_id
        ).first()
        if existing is not None:
            if existing.target_id != target_id or existing.refund_id != refund_id:
                raise GoEscrowConflict("Custom cancellation identity changed.")
            assert_pending_cancellation(cursor, existing, finalized=True)
            return existing
        if refund.entitlement_adjusted or not refund.requires_review:
            raise GoEscrowConflict("Custom refund is not pending exact cancellation.")
        allocation = (
            CustomGoPeriodAllocation.objects.select_for_update(nowait=True)
            .filter(
                period_id=period_id,
                workspace_id=workspace_id,
            )
            .first()
        )
        if allocation is not None and (
            allocation.target_id != target_id
            or allocation.activation_confirmed_at is not None
            or allocation.reconciled_at is not None
            or allocation.cancelled_at is not None
        ):
            raise GoEscrowConflict(
                "Custom cancellation cannot erase activated authority."
            )
        cursor.execute("SELECT clock_timestamp()")
        cancelled = cursor.fetchone()[0]
        cancellation = CustomPendingCancellation.objects.create(
            period_id=period_id,
            workspace_id=workspace_id,
            refund_id=refund_id,
            target_id=target_id,
            terms_digest=period.quote.terms_digest,
            runtime_manifest_digest=period.quote.policy.runtime_manifest_digest,
            cancelled_at=cancelled,
        )
        if allocation is not None:
            allocation.cancelled_at = cancelled
            allocation.save(update_fields=["cancelled_at"])
        refund.entitlement_adjusted = True
        refund.requires_review = False
        refund.save(
            update_fields=["entitlement_adjusted", "requires_review", "updated_at"]
        )
        assert_pending_cancellation(cursor, cancellation, finalized=True)
        return cancellation
