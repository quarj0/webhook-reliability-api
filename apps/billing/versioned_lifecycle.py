"""Bounded same-DB source financial lifecycle, never a provider charge.

Existing owner-only SQL and paid anchors decide exact settlement/activation.
No renewal, new charge, provider I/O or per-workspace switch.
"""
import logging

from django.db import DatabaseError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from .custom_runtime import activate_paid_custom_period, request_custom_seal
from .event_plan_free import _close_free_lot
from .event_plan_runtime import activate_paid_event_plan
from .go_escrow import GoEscrowConflict
from .models import (
    CustomGoPeriodAllocation,
    CustomWorkspacePeriod,
    EventPlanFreePeriod,
    EventPlanPurchase,
)
from .workspace_entitlements import lock_workspace

logger=logging.getLogger(__name__)
BATCH=50


def _runtime_target():
    if connection.vendor!="postgresql" or connection.in_atomic_block:
        return None
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regclass('hookstride_data.versioned_billing_connection_pin') IS NOT NULL",
        )
        if cursor.fetchone()!=(True,):
            return None
        cursor.execute(
            """SELECT p.target_id,p.runtime_manifest_digest,
                      p.commissioning_until>clock_timestamp()
               FROM hookstride_data.versioned_billing_connection_pin p
               JOIN hookstride_data.workspace_escrow_authority a ON a.singleton AND a.id=p.target_id
               CROSS JOIN pg_control_system() c JOIN pg_database d ON d.datname=current_database()
               WHERE p.singleton AND p.database_oid=d.oid AND p.server_address=inet_server_addr()
                 AND p.server_port=inet_server_port()
                 AND p.system_identifier_sha256=encode(
                    sha256(convert_to(c.system_identifier::text,'UTF8')),'hex')
                 AND NOT pg_is_in_recovery()
                 AND hookstride_data.versioned_billing_connection_pins_private()""",
        )
        return cursor.fetchone()


def _owner_lock(cursor,workspace_id,target_id):
    cursor.execute("SET LOCAL lock_timeout='2s'")
    cursor.execute("SET LOCAL statement_timeout='10s'")
    cursor.execute("SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton")
    if cursor.fetchone()!=(target_id,):
        raise GoEscrowConflict("Exact versioned lifecycle target unavailable.")
    cursor.execute(
        "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))",
        (f"hookstride-go-escrow:{workspace_id}",),
    )
    if cursor.fetchone()!=(True,):
        raise GoEscrowConflict("Versioned financial workspace busy.")
    lock_workspace(workspace_id)


def terminal_event_lots(target_id,limit):
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT l.workspace_id,l.lot_id FROM hookstride_data.event_plan_meter_lots l
               LEFT JOIN public.billing_eventplanpurchase p
                 ON p.id=l.purchase_id AND p.workspace_id=l.workspace_id
               LEFT JOIN public.billing_eventplanlegacyreservation r
                 ON r.id=l.source_reservation_id AND r.workspace_id=l.workspace_id
               WHERE l.target_id=%s AND l.sealed_at IS NULL AND l.free_period_id IS NULL
                 AND ((p.id IS NOT NULL AND (
                      (p.revoked_at<=clock_timestamp() AND p.seal_requested_at<=p.revoked_at)
                      OR (l.kind='team' AND l.period_ends_at<=clock_timestamp())))
                    OR (r.id IS NOT NULL AND r.revoked_at<=clock_timestamp()))
               ORDER BY l.activated_at,l.lot_id LIMIT %s""",(target_id,limit),
        )
        return cursor.fetchall()


@transaction.atomic(durable=True)
def reconcile_terminal_event_lot(workspace_id,target_id,lot_id):
    with connection.cursor() as cursor:
        _owner_lock(cursor,workspace_id,target_id)
        cursor.execute(
            "SELECT hookstride_data.reconcile_event_plan_lot(%s,%s,%s)",
            (workspace_id,target_id,lot_id),
        )
        return cursor.fetchone()[0]


@transaction.atomic(durable=True)
def reconcile_expired_free(workspace_id,target_id,period_id):
    with connection.cursor() as cursor:
        _owner_lock(cursor,workspace_id,target_id)
        cursor.execute("SELECT clock_timestamp()")
        now=cursor.fetchone()[0]
        period=EventPlanFreePeriod.objects.select_for_update(nowait=True).filter(
            pk=period_id,workspace_id=workspace_id,target_id=target_id,
            sealed_at__isnull=True,period_ends_at__lte=now,
        ).first()
        if period is None:
            return False
        _close_free_lot(cursor,period,"expired")
        return True


@transaction.atomic(durable=True)
def reconcile_terminal_custom(workspace_id,target_id,period_id):
    with connection.cursor() as cursor:
        _owner_lock(cursor,workspace_id,target_id)
        cursor.execute("SELECT clock_timestamp()")
        now=cursor.fetchone()[0]
        row=CustomGoPeriodAllocation.objects.select_for_update(nowait=True).filter(
            workspace_id=workspace_id,target_id=target_id,period_id=period_id,
            activation_confirmed_at__isnull=False,reconciled_at__isnull=True,
            cancelled_at__isnull=True,
        ).filter(Q(period__revoked_at__lte=now)|Q(period__ends_at__lte=now)).first()
        if row is None:
            return False
        request_custom_seal(workspace_id=workspace_id,period_id=period_id)
        cursor.execute(
            "SELECT hookstride_data.custom_reconcile_stopped_period(%s,%s)",
            (period_id,workspace_id),
        )
        return cursor.fetchone() is not None


def reconcile_terminal(target_id,limit=BATCH):
    """Only expiry or explicit verified stop, not depletion of active Flex."""
    now=timezone.now()
    rows=[
        (reconcile_terminal_event_lot,workspace,target_id,lot)
        for workspace,lot in terminal_event_lots(target_id,limit)
    ]
    rows += [
        (reconcile_expired_free,workspace,target_id,period)
        for workspace,period in EventPlanFreePeriod.objects.filter(
            target_id=target_id,sealed_at__isnull=True,period_ends_at__lte=now,
        ).order_by("period_ends_at","pk").values_list("workspace_id","pk")[:limit]
    ]
    rows += [
        (reconcile_terminal_custom,workspace,target_id,period)
        for workspace,period in CustomGoPeriodAllocation.objects.filter(
            target_id=target_id,activation_confirmed_at__isnull=False,
            reconciled_at__isnull=True,cancelled_at__isnull=True,
        ).filter(Q(period__revoked_at__lte=now)|Q(period__ends_at__lte=now))
         .order_by("period__ends_at","pk").values_list("workspace_id","period_id")[:limit]
    ]
    completed=blocked=0
    for operation,*args in rows:
        try:
            completed+=bool(operation(*args))
        except (DatabaseError,GoEscrowConflict):
            blocked+=1
    return completed,blocked


def activate_verified_pending(target_id,manifest,limit=BATCH):
    """Only already verified immutable paid purchases; never issue a charge."""
    now=timezone.now()
    event=[
        (deadline,workspace,pk,False)
        for deadline,workspace,pk in EventPlanPurchase.objects.filter(
            activated_at__isnull=True,revoked_at__isnull=True,
            activation_review_at__isnull=True,activation_deadline__gt=now,
            quote__policy__runtime_manifest_digest=manifest,
            workspace__is_active=True,record__status="succeeded",record__provider_status="success",
        ).order_by("activation_deadline","pk").values_list(
            "activation_deadline","workspace_id","pk",
        )[:limit]
    ]
    custom=[
        (deadline,workspace,pk,True)
        for deadline,workspace,pk in CustomWorkspacePeriod.objects.filter(
            starts_at__isnull=True,revoked_at__isnull=True,
            activation_review_at__isnull=True,activation_deadline__gt=now,
            quote__policy__runtime_manifest_digest=manifest,
            workspace__is_active=True,record__status="succeeded",record__provider_status="success",
        ).order_by("activation_deadline","pk").values_list(
            "activation_deadline","workspace_id","pk",
        )[:limit]
    ]
    completed=blocked=0
    for _,workspace,pk,is_custom in sorted(event+custom)[:limit]:
        try:
            if is_custom:
                activate_paid_custom_period(workspace_id=workspace,period_id=pk,target_id=target_id)
            else:
                activate_paid_event_plan(workspace_id=workspace,purchase_id=pk,target_id=target_id)
            completed+=1
        except (DatabaseError,GoEscrowConflict):
            blocked+=1
    return completed,blocked


def run_versioned_billing_lifecycle():
    """Normal no-op on legacy-only schema; actual same-DB pin is mandatory."""
    try:
        runtime=_runtime_target()
        if runtime is None:
            return {"reconciled":0,"activated":0,"blocked":0}
        target,manifest,commissioned=runtime
        reconciled,blocked=reconcile_terminal(target)
        activated=0
        if commissioned:
            # The individual source activation transaction independently
            # requires its complete actual readiness before any new grant.
            activated,activation_blocked=activate_verified_pending(target,manifest)
            blocked+=activation_blocked
        return {"reconciled":reconciled,"activated":activated,"blocked":blocked}
    except (DatabaseError,GoEscrowConflict):
        logger.warning("Versioned billing lifecycle authority unavailable; retry later")
        return {"reconciled":0,"activated":0,"blocked":1}
