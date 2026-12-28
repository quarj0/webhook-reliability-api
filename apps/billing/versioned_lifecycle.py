"""Bounded same-DB source financial lifecycle, never a provider charge.

Existing owner-only SQL and paid anchors decide exact settlement/activation.
No renewal, new charge, provider I/O or per-workspace switch.
"""
import logging
from uuid import UUID

from django.core.cache import cache
from django.db import DatabaseError, connection, transaction
from django.db.models import Q
from django.utils import timezone
from redis.exceptions import RedisError

from .custom_runtime import activate_paid_custom_period, request_custom_seal
from .event_plan_free import _close_free_lot, activate_free_period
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


def activate_verified_pending(target_id,manifest,limit=BATCH,*,prepare_delivery=None):
    """Only already verified immutable paid purchases; never issue a charge."""
    from .paid_activation_configuration import atomic_paid_configuration_installed

    if prepare_delivery is None and connection.vendor=="postgresql":
        with connection.cursor() as cursor:
            if atomic_paid_configuration_installed(cursor):
                # Correct normal config-sync owns actual target keys and can
                # commit paid authority and full delivery configuration.
                return 0,0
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
                activate_paid_custom_period(
                    workspace_id=workspace,period_id=pk,target_id=target_id,
                    **({"prepare_delivery":prepare_delivery} if prepare_delivery else {}),
                )
            else:
                activate_paid_event_plan(
                    workspace_id=workspace,purchase_id=pk,target_id=target_id,
                    **({"prepare_delivery":prepare_delivery} if prepare_delivery else {}),
                )
            completed+=1
        except (DatabaseError,GoEscrowConflict):
            blocked+=1
    return completed,blocked


def eligible_free_calendar_workspaces(target_id, after=None, limit=BATCH):
    """Bounded current target candidates; actual activation revalidates under locks.

    Existing source and target histories remain immutable. Skip active paid
    or current-calendar Free authorities rather than creating a replacement.
    """
    if type(limit) is not int or not 1 <= limit <= BATCH:
        raise ValueError("Invalid bounded Free calendar batch.")
    after=UUID(str(after)) if after is not None else None
    target_id=UUID(str(target_id))
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT a.id FROM public.webhooks_account a
            WHERE a.is_active AND (%s::uuid IS NULL OR a.id>%s::uuid)
              AND (EXISTS(SELECT FROM public.billing_eventplanfreeperiod f
                    WHERE f.workspace_id=a.id AND f.target_id=%s)
                OR EXISTS(SELECT FROM public.billing_eventplanpurchase p
                    WHERE p.workspace_id=a.id AND p.activated_at IS NOT NULL)
                OR EXISTS(SELECT FROM public.billing_customworkspaceperiod p
                    WHERE p.workspace_id=a.id AND p.starts_at IS NOT NULL))
              AND NOT EXISTS(SELECT FROM public.billing_eventplanfreeperiod f
                    WHERE f.workspace_id=a.id
                      AND f.calendar_month=date_trunc('month',
                          clock_timestamp() AT TIME ZONE 'UTC')::date)
              AND NOT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                    WHERE l.workspace_id=a.id AND l.sealed_at IS NULL)
              AND NOT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
                    WHERE g.workspace_id=a.id AND g.sealed_at IS NULL)
              AND NOT EXISTS(SELECT FROM public.billing_workspaceenterprisecontract c
                    WHERE c.workspace_id=a.id AND c.status='approved'
                      AND c.valid_until>clock_timestamp())
              AND (SELECT count(*) FROM public.webhooks_project p
                    WHERE p.account_id=a.id AND p.environment='production' AND p.is_active)=1
              AND EXISTS(SELECT FROM public.webhooks_project s
                    JOIN hookstride_data.projects p ON p.id=s.id
                    JOIN hookstride_data.workspace_intake_projects b
                      ON b.project_id=p.id AND b.workspace_id=a.id
                    WHERE s.account_id=a.id AND s.environment='production' AND s.is_active
                      AND p.active AND p.environment='production'
                      AND p.config_expires_at>clock_timestamp()
                      AND p.versioned_billing_target_id=%s AND p.versioned_delivery_target_id=%s
                      AND s.django_admission_epoch=p.delivery_authority_handoff_epoch
                      AND hookstride_data.versioned_delivery_configuration_fresh(p.id,false))
            ORDER BY a.id LIMIT %s
        """,(after,after,target_id,target_id,target_id,limit))
        return [row[0] for row in cursor.fetchall()]


def renew_eligible_free_calendars(target_id, manifest, *, after=None, limit=BATCH):
    """No implicit extra allowance or paid renewal; each grant has exact source guard."""
    workspaces=eligible_free_calendar_workspaces(target_id,after,limit)
    completed=blocked=0
    for workspace_id in workspaces:
        try:
            activate_free_period(workspace_id=workspace_id,target_id=target_id,
                                 runtime_manifest_digest=manifest)
            completed+=1
        except (DatabaseError,GoEscrowConflict):
            blocked+=1
    return completed,blocked,workspaces[-1] if workspaces else None


def _advance_free_calendar_page(target_id,manifest):
    # The cursor is only a liveness hint, not a financial or authorization
    # witness. The target/source transactions recheck every candidate. A lost
    # cache entry safely restarts the bounded keyset scan.
    key=f"hookstride:billing:free-calendar-scan:{target_id}"
    try:
        stored=cache.get(key)
        after=UUID(stored) if isinstance(stored,str) else None
    except (ValueError, TypeError, RedisError, ConnectionError, TimeoutError):
        after=None
    completed,blocked,after=renew_eligible_free_calendars(
        target_id,manifest,after=after,
    )
    try:
        cache.set(key,str(after) if after is not None else None,timeout=3600)
    except (RedisError, ConnectionError, TimeoutError):
        logger.warning("Free calendar scan cursor unavailable; retry next page")
    return completed,blocked


def run_versioned_billing_lifecycle():
    """Normal no-op on legacy-only schema; actual same-DB pin is mandatory."""
    try:
        runtime=_runtime_target()
        if runtime is None:
            return {"reconciled":0,"activated":0,"free_renewed":0,"blocked":0}
        target,manifest,commissioned=runtime
        reconciled,blocked=reconcile_terminal(target)
        activated=free_renewed=0
        if commissioned:
            # The source service owns the signing root. Observe the private
            # network round trip before individual activation transactions.
            # A missing receipt never affects already-funded reconciliation.
            from apps.destinations.versioned_mtls_runtime_health import refresh_mtls_runtime_health
            from apps.events.versioned_control_wire import refresh_private_control_wire

            refresh_private_control_wire()
            refresh_mtls_runtime_health(target,manifest)
            # The individual source activation transaction independently
            # requires its complete actual readiness before any new grant.
            activated,activation_blocked=activate_verified_pending(target,manifest)
            blocked+=activation_blocked
            free_renewed,calendar_blocked=_advance_free_calendar_page(target,manifest)
            blocked+=calendar_blocked
        return {"reconciled":reconciled,"activated":activated,"free_renewed":free_renewed,
                "blocked":blocked}
    except (DatabaseError,GoEscrowConflict):
        logger.warning("Versioned billing lifecycle authority unavailable; retry later")
        return {"reconciled":0,"activated":0,"free_renewed":0,"blocked":1}
