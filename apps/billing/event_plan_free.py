"""Review-only exact Free monthly source/target authority, no automatic grant."""

from uuid import UUID, uuid4

from django.db import connection, transaction

from apps.webhooks.models import Project

from .go_escrow import GoEscrowConflict
from .models import EventPlanFreeCustomTransition, EventPlanFreePeriod
from .workspace_entitlements import lock_workspace


def free_period_runtime_ready(workspace_id,target_id,runtime_manifest_digest):
    """No normal signup/period rollover without exact observed runtime."""
    from .runtime_preflight import runtime_preflight

    return runtime_preflight(
        workspace_id,runtime_manifest_digest,1,target_id=target_id,plan="free",
    )


def _close_free_lot(cursor, period, reason, transition_purchase_id=None, *, custom_period_id=None):
    cursor.execute(
        """SELECT l.lot_id,l.consumed,l.sealed_at,l.allocated
           FROM hookstride_data.event_plan_meter_lots l
           WHERE l.free_period_id=%s AND l.workspace_id=%s AND l.target_id=%s
             AND l.published_at=l.activated_at AND l.kind='free' FOR UPDATE""",
        (period.pk,period.workspace_id,period.target_id),
    )
    lot=cursor.fetchone()
    if lot is None or lot[2] is not None or lot[3]!=50000:
        raise GoEscrowConflict("Exact current Free target lot unavailable.")
    cursor.execute("SELECT hookstride_data.event_plan_meter_verify_lot(%s,%s)",
                   (period.workspace_id,lot[0]))
    if cursor.fetchone()!=(True,):
        raise GoEscrowConflict("Free usage proof unavailable.")
    cursor.execute(
        """UPDATE hookstride_data.event_plan_meter_lots SET sealed_at=clock_timestamp()
           WHERE lot_id=%s AND sealed_at IS NULL RETURNING sealed_at""",(lot[0],),
    )
    stamp=cursor.fetchone()
    if stamp is None:
        raise GoEscrowConflict("Free target stopped concurrently.")
    if reason=="custom_transfer":
        if custom_period_id is None or transition_purchase_id is not None:
            raise GoEscrowConflict("Exact Custom transition unavailable.")
        EventPlanFreeCustomTransition.objects.create(
            free_period=period,custom_period_id=custom_period_id,target_id=period.target_id,
            sealed_at=stamp[0],consumed=lot[1],
        )
    elif custom_period_id is not None:
        raise GoEscrowConflict("Unexpected Custom transition.")
    period.sealed_at=stamp[0]
    period.consumed=lot[1]
    period.seal_reason=reason
    period.transition_purchase_id=transition_purchase_id
    period.save(update_fields=["sealed_at","consumed","seal_reason","transition_purchase"])
    if reason=="custom_transfer":
        return {
            "free_period":str(period.pk),"lot_id":str(lot[0]),"target":str(period.target_id),
            "consumed":lot[1],"sealed_at":stamp[0].isoformat(),"custom_period":str(custom_period_id),
        }
    return None


def seal_free_for_paid(cursor, workspace_id, target_id, purchase_id):
    """Only invoked within the same paid activation transaction after readiness."""
    periods=list(EventPlanFreePeriod.objects.select_for_update().filter(
        workspace_id=workspace_id,sealed_at__isnull=True,
    )[:2])
    if len(periods)>1:
        raise GoEscrowConflict("Unexpected open Free calendar inventory.")
    if periods:
        period=periods[0]
        if period.target_id!=target_id:
            raise GoEscrowConflict("Free period target differs.")
        _close_free_lot(cursor,period,"paid_transition",purchase_id)


def seal_free_for_custom(cursor, workspace_id, target_id, custom_period_id):
    """No pre-payment fence; exact paid Custom transition in the same source transaction."""
    periods=list(EventPlanFreePeriod.objects.select_for_update().filter(
        workspace_id=workspace_id,sealed_at__isnull=True,
    )[:2])
    if len(periods)>1:
        raise GoEscrowConflict("Unexpected open Free calendar inventory.")
    if periods:
        period=periods[0]
        if period.target_id!=target_id:
            raise GoEscrowConflict("Free period target differs.")
        return _close_free_lot(cursor,period,"custom_transfer",custom_period_id=custom_period_id)
    return None


@transaction.atomic(durable=True)
def activate_free_period(*, workspace_id,target_id,runtime_manifest_digest):
    """Actual isolated same-database grant, preserving old month/source evidence."""
    return _activate_free_period_locked(
        workspace_id=workspace_id,target_id=target_id,
        runtime_manifest_digest=runtime_manifest_digest,
    )


def _activate_free_period_locked(*, workspace_id,target_id,runtime_manifest_digest):
    if not connection.in_atomic_block:
        raise GoEscrowConflict("Free activation requires an exact source transaction.")
    workspace_id,target_id=map(UUID,map(str,(workspace_id,target_id)))
    if connection.vendor!="postgresql":
        raise GoEscrowConflict("Exact Free same-database runtime unavailable.")
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='2s'")
        cursor.execute("SET LOCAL statement_timeout='15s'")
        cursor.execute("SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton")
        if cursor.fetchone()!=(target_id,):
            raise GoEscrowConflict("Exact Free target unavailable.")
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"hookstride-go-escrow:{workspace_id}",),
        )
        lock_workspace(workspace_id,require_active=True)
        if not free_period_runtime_ready(workspace_id,target_id,runtime_manifest_digest):
            raise GoEscrowConflict("Free versioned runtime not commissioned.")
        cursor.execute("""
            WITH observed AS MATERIALIZED (
                SELECT date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC') AS month_at
            )
            SELECT month_at::date,month_at AT TIME ZONE 'UTC',
                   (month_at+interval '1 month') AT TIME ZONE 'UTC' FROM observed
        """)
        month,start,end=cursor.fetchone()
        existing=EventPlanFreePeriod.objects.select_for_update().filter(
            workspace_id=workspace_id,calendar_month=month,
        ).first()
        if existing is not None:
            if existing.sealed_at is not None or existing.target_id!=target_id:
                raise GoEscrowConflict("Free calendar already finalized; no reset.")
            cursor.execute(
                """SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                   WHERE l.free_period_id=%s AND l.workspace_id=%s AND l.target_id=%s
                     AND l.runtime_manifest_digest=%s AND l.published_at=l.activated_at
                     AND l.sealed_at IS NULL
                     AND hookstride_data.event_plan_meter_source_matches(l))""",
                (existing.pk,workspace_id,target_id,runtime_manifest_digest),
            )
            if cursor.fetchone()!=(True,):
                raise GoEscrowConflict("Original Free target proof unavailable.")
            return existing
        expired=list(EventPlanFreePeriod.objects.select_for_update().filter(
            workspace_id=workspace_id,sealed_at__isnull=True,period_ends_at__lte=start,
        )[:2])
        if len(expired)>1:
            raise GoEscrowConflict("Unexpected expired Free calendar inventory.")
        for period in expired:
            if period.target_id!=target_id:
                raise GoEscrowConflict("Historical Free target differs.")
            _close_free_lot(cursor,period,"expired")
        projects=list(Project.objects.select_for_update().filter(
            account_id=workspace_id,environment=Project.Environment.PRODUCTION,is_active=True,
        ).order_by("pk")[:2])
        if len(projects)!=1:
            raise GoEscrowConflict("Free requires exactly one active Production project.")
        project=projects[0]
        if project.django_admission_epoch is None:
            project.django_admission_epoch=uuid4()
            project.save(update_fields=["django_admission_epoch"])
        period_id,lot_id=uuid4(),uuid4()
        cursor.execute(
            """WITH clock AS MATERIALIZED (SELECT clock_timestamp() instant),
               terms AS MATERIALIZED (
                 SELECT encode(sha256(convert_to(
                     'hookstride-free-calendar-50k-payload64-v1','UTF8')),'hex') digest
               )
               INSERT INTO public.billing_eventplanfreeperiod
                 (id,workspace_id,calendar_month,period_starts_at,period_ends_at,activated_at,
                  activation_project_id,target_id,runtime_manifest_digest,terms_sha256,
                  source_digest,
                  units,retention_days,project_limit,payload_policy,seal_reason)
               SELECT %s,%s,%s,%s,%s,clock.instant,%s,%s,%s,terms.digest,
                 encode(sha256(convert_to(jsonb_build_object(
                   'workspace',%s::uuid,'target',%s::uuid,'month',%s::date,'project',%s::uuid,
                   'manifest',%s::text,'activated_at',clock.instant,'terms',terms.digest
                 )::text,'UTF8')),'hex'),50000,7,1,'payload-64kib-v1',''
               FROM clock,terms RETURNING activated_at,terms_sha256,source_digest""",
            (period_id,workspace_id,month,start,end,project.pk,target_id,runtime_manifest_digest,
             workspace_id,target_id,month,project.pk,runtime_manifest_digest),
        )
        activated,terms,digest=cursor.fetchone()
        cursor.execute(
            """INSERT INTO hookstride_data.event_plan_meter_lots
               (lot_id,workspace_id,target_id,free_period_id,kind,policy,terms_sha256,
                runtime_manifest_digest,activation_digest,allocated,activated_at,period_ends_at)
               VALUES(%s,%s,%s,%s,'free','payload-64kib-v1',%s,%s,%s,50000,%s,%s)""",
            (lot_id,workspace_id,target_id,period_id,terms,runtime_manifest_digest,
             digest,activated,end),
        )
        cursor.execute(
            """INSERT INTO hookstride_data.event_plan_meter_projects(lot_id,workspace_id,project_id)
               VALUES(%s,%s,%s)""",(lot_id,workspace_id,project.pk),
        )
        cursor.execute(
            """UPDATE hookstride_data.event_plan_meter_lots SET published_at=activated_at,
               authority_until=least(clock_timestamp()+interval '90 seconds',period_ends_at)
               WHERE lot_id=%s""",(lot_id,),
        )
        cursor.execute(
            "SELECT to_regprocedure('hookstride_data.wake_event_plan_holds(uuid,uuid)')",
        )
        if cursor.fetchone()[0] is not None:
            cursor.execute(
                "SELECT hookstride_data.wake_event_plan_holds(%s,%s)",
                (workspace_id,target_id),
            )
        return EventPlanFreePeriod.objects.get(pk=period_id)
