"""Review-only paid pending → same-DB event-plan activation.

The independent runtime preflight and owner-bound sandbox evidence gate all
new purchases. The durable activation transaction repeats financial scope.
"""

import hashlib
import json
from datetime import timedelta
from uuid import UUID, uuid4

from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Project

from .event_plan_authority import event_plan_eligible, verified_event_plan_purchase
from .go_escrow import GoEscrowConflict, _settle_locked, _target_usage, _usage_matches_grant
from .models import (
    EventPlanFreePeriod,
    EventPlanLegacyReservation,
    EventPlanPurchase,
    WorkspaceGoAllocation,
)
from .workspace_entitlements import active_paid_subscriptions, lock_workspace


def checkout_runtime_ready(project, policy, selection):
    """Require actual independently observed runtime and exact source scope."""
    from .payment_sandbox_evidence import sandbox_policy_valid
    from .runtime_preflight import runtime_preflight

    if (
        not sandbox_policy_valid(policy) or not isinstance(selection,dict)
        or selection.get("plan") not in {"flex","team"} or selection.get("plan")!=policy.plan_code
    ):
        return False
    return runtime_preflight(
        project.account_id,policy.runtime_manifest_digest,selection.get("workspace_projects"),
        project_id=project.pk,plan=policy.plan_code,transfer_legacy=True,
    )


def activation_runtime_ready(purchase, target_id):
    """Independent exact paid-pending preflight; no clock or charge here."""
    from .payment_sandbox_evidence import sandbox_policy_valid
    from .runtime_preflight import runtime_preflight

    policy=purchase.quote.policy
    if (
        not sandbox_policy_valid(policy,require_current_gateway=False)
        or purchase.activated_at is not None
    ):
        return False
    return runtime_preflight(
        purchase.workspace_id,policy.runtime_manifest_digest,purchase.project_limit,
        target_id=target_id,project_id=purchase.quote.project_id,plan=purchase.plan_code,
        transfer_legacy=True,
    )


def legacy_purchase_allowed(workspace_id):
    # Historical versioned authority is protected until actual reconciliation.
    return not (
        EventPlanPurchase.objects.filter(workspace_id=workspace_id).exists()
        or EventPlanFreePeriod.objects.filter(workspace_id=workspace_id).exists()
    )


def erasure_allowed(workspace_id):
    return legacy_purchase_allowed(workspace_id)


def legacy_intake_allowed(workspace_id):
    """Pending/abandoned payment does not stop old already funded admission."""
    return not (
        EventPlanPurchase.objects.filter(
            workspace_id=workspace_id, activated_at__isnull=False,
        ).exists()
        or EventPlanLegacyReservation.objects.filter(workspace_id=workspace_id).exists()
        or EventPlanFreePeriod.objects.filter(workspace_id=workspace_id).exists()
    )


def versioned_workspace_resource_plan(workspace_id):
    """Workspace-owned paid scope from exact activated target, not one project subscription.

    None means no activated versioned history; existing legacy contracts retain
    their behavior. An unavailable witness never silently falls back to legacy
    capacity. This owner-side rehearsal still requires commissioned control
    reader authority before customer-facing billing activation.
    """
    try:
        if not (EventPlanPurchase.objects.filter(
            workspace_id=workspace_id,activated_at__isnull=False,
        ).exists() or EventPlanFreePeriod.objects.filter(workspace_id=workspace_id).exists()):
            return None
        if connection.vendor!="postgresql":
            return ("unavailable",None)
        with transaction.atomic(),connection.cursor() as cursor:
            cursor.execute(
                """SELECT EXISTS(
                   SELECT FROM public.billing_eventplanpurchase p
                   WHERE p.workspace_id=%(workspace)s AND p.activated_at<=clock_timestamp()
                     AND p.revoked_at IS NULL AND p.seal_requested_at IS NULL
                     AND p.activation_review_at IS NULL
                     AND (p.period_ends_at IS NULL OR p.period_ends_at>clock_timestamp())
                     AND NOT EXISTS(SELECT FROM public.billing_eventplanlotreconciliation r
                                    WHERE r.purchase_id=p.id)
                     AND NOT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                       WHERE l.purchase_id=p.id AND l.workspace_id=p.workspace_id
                         AND l.sealed_at IS NULL)
                   UNION ALL
                   SELECT FROM public.billing_eventplanfreeperiod f
                   WHERE f.workspace_id=%(workspace)s AND f.sealed_at IS NULL
                     AND f.period_ends_at>clock_timestamp()
                     AND NOT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                       WHERE l.free_period_id=f.id AND l.workspace_id=f.workspace_id
                         AND l.sealed_at IS NULL)
                   UNION ALL
                   SELECT FROM public.billing_eventplanlegacyreservation r
                   WHERE r.workspace_id=%(workspace)s AND r.revoked_at IS NULL
                     AND r.reconciled_at IS NULL
                     AND NOT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                       WHERE l.source_reservation_id=r.id AND l.workspace_id=r.workspace_id
                         AND l.sealed_at IS NULL)
                   UNION ALL
                   SELECT FROM hookstride_data.workspace_intake_grants g
                   WHERE g.workspace_id=%(workspace)s AND g.sealed_at IS NULL)""",
                {"workspace":workspace_id},
            )
            if cursor.fetchone()[0] is True:
                return ("unavailable",None)
            cursor.execute(
                """SELECT l.kind,l.consumed<l.allocated,
                          a.id IS NOT NULL AND l.published_at=l.activated_at
                            AND l.consumed BETWEEN 0 AND l.allocated
                            AND hookstride_data.event_plan_meter_source_matches(l)
                   FROM hookstride_data.event_plan_meter_lots l
                   LEFT JOIN hookstride_data.workspace_escrow_authority a
                     ON a.singleton AND a.id=l.target_id
                   WHERE l.workspace_id=%s
                     AND l.sealed_at IS NULL AND l.activated_at<=clock_timestamp()
                     AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
                   ORDER BY (l.kind='team') DESC,(l.consumed<l.allocated) DESC,l.lot_id LIMIT 65""",
                (workspace_id,),
            )
            rows=cursor.fetchall()
            if len(rows)>64 or any(valid is not True for _,_,valid in rows):
                return ("unavailable",None)
            rows=[(kind,available) for kind,available,_ in rows]
    except DatabaseError:
        return ("unavailable",None)
    if any(kind=="team" for kind,_ in rows):
        return ("team",10)
    if any(kind=="flex" and available for kind,available in rows):
        return ("flex",3)
    if any(kind=="flex" for kind,_ in rows):
        # Existing prepaid terms: an exact, still-open depleted Flex pack
        # keeps paid feature identity but admits no additional project.
        return ("flex",1)
    if any(kind=="free" for kind,_ in rows):
        return ("free",1)
    # No legacy/Free reopening from absent, sealed or partial target
    # evidence; a separate commissioned Free/financial transition owns it.
    return ("unavailable",None)


def paid_purchase_activation_confirmed(purchase):
    """Verify the exact historical target evidence; no invented paid state."""
    if not purchase.activated_at or not purchase.activation_digest:
        return False
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                """SELECT EXISTS(
                   SELECT FROM hookstride_data.event_plan_meter_lots lot
                   JOIN hookstride_data.workspace_escrow_authority a
                     ON a.singleton AND a.id=lot.target_id
                   WHERE lot.purchase_id=%s AND lot.workspace_id=%s
                     AND lot.kind=%s AND lot.policy=%s AND lot.allocated=%s
                     AND lot.terms_sha256=%s AND lot.runtime_manifest_digest=%s
                     AND lot.activation_digest=%s AND lot.activated_at=%s
                     AND lot.period_ends_at IS NOT DISTINCT FROM %s
                     AND lot.published_at=lot.activated_at)""",
                (purchase.pk,purchase.workspace_id,purchase.plan_code,
                 purchase.payload_policy,purchase.credit_units,purchase.quote.terms_digest,
                 purchase.quote.policy.runtime_manifest_digest,purchase.activation_digest,
                 purchase.activated_at,purchase.period_ends_at),
            )
            return cursor.fetchone()[0] is True
    except DatabaseError:
        return False


def _settle_previous_grants(cursor, workspace_id, target_id):
    """Seal old target and exact source counters under the same transaction."""
    rows = list(WorkspaceGoAllocation.objects.select_for_update().filter(
        workspace_id=workspace_id, consumed__isnull=True,
    ).order_by("month")[:13])
    cursor.execute(
        """SELECT allocation_id,month,allocation_epoch,allocated,expires_at,consumed
           FROM hookstride_data.workspace_intake_grants
           WHERE workspace_id=%s AND sealed_at IS NULL ORDER BY month LIMIT 13 FOR UPDATE""",
        (workspace_id,),
    )
    targets = cursor.fetchall()
    if len(rows)>12 or len(rows)!=len(targets):
        raise GoEscrowConflict("Legacy reservation inventory requires exact reconciliation.")
    receipts = []
    for old, target in zip(rows, targets, strict=True):
        if (
            old.target_id != target_id or old.refund_seal_requested_at is not None
            or target[:5] != (old.pk,old.month,old.epoch,old.units,old.expires_at)
        ):
            raise GoEscrowConflict("Legacy source and target authority differ.")
        if (
            not isinstance(old.project_ids,list) or not old.project_ids
            or len(set(old.project_ids))!=len(old.project_ids)
            or Project.objects.filter(
                pk__in=old.project_ids,account_id=workspace_id,
                environment=Project.Environment.PRODUCTION,
            ).count()!=len(old.project_ids)
        ):
            raise GoEscrowConflict("Legacy source project scope differs.")
        cursor.execute(
            "SELECT project_id FROM hookstride_data.workspace_intake_grant_projects "
            "WHERE allocation_id=%s", (old.pk,),
        )
        if {str(pid) for (pid,) in cursor} != set(old.project_ids):
            raise GoEscrowConflict("Legacy target project scope differs.")
        consumed, usage = target[5], _target_usage(cursor, workspace_id, old.month)
        if not _usage_matches_grant(old, consumed, usage):
            raise GoEscrowConflict("Legacy target usage differs from reservation.")
        cursor.execute(
            """UPDATE hookstride_data.workspace_intake_grants SET sealed_at=clock_timestamp()
               WHERE workspace_id=%s AND month=%s AND allocation_id=%s AND sealed_at IS NULL
               RETURNING sealed_at""",
            (workspace_id,old.month,old.pk),
        )
        sealed = cursor.fetchone()
        if sealed is None:
            raise GoEscrowConflict("Legacy grant changed during transition.")
        _settle_locked(workspace_id,old.pk,consumed,usage,observed_at=sealed[0])
        receipts.append({"allocation":str(old.pk),"consumed":consumed,"usage":usage})
    # A held-but-expired row must still finish its original scrub/notice transaction.
    cursor.execute(
        "SELECT EXISTS(SELECT FROM hookstride_data.credit_holds "
        "WHERE workspace_id=%s AND state='held')", (workspace_id,),
    )
    if cursor.fetchone()[0]:
        raise GoEscrowConflict("Resolve existing credit holds under their original terms.")
    return receipts


def _reserve_old_flex(purchase, target_id):
    subscriptions = list(ProjectSubscription.objects.select_for_update().filter(
        project__account_id=purchase.workspace_id,
        project__environment=Project.Environment.PRODUCTION,
        plan_code="flex",
    ).order_by("pk")[:purchase.project_limit+1])
    if len(subscriptions)>purchase.project_limit:
        raise GoEscrowConflict("Legacy Flex inventory requires exact reconciliation.")
    result=[]
    for subscription in subscriptions:
        if not isinstance(subscription.metadata,dict):
            raise GoEscrowConflict("Legacy Flex metadata is not exact.")
        balance=subscription.metadata.get("flex_credits",0)
        if type(balance) is not int or not 0<=balance<2**63:
            raise GoEscrowConflict("Legacy Flex balance is not exact.")
        if balance==0:
            continue
        if (
            subscription.status!=ProjectSubscription.Status.ACTIVE
            or subscription.provider not in (
                ProjectSubscription.Provider.DIRECT,ProjectSubscription.Provider.MANUAL,
            )
            or EventPlanLegacyReservation.objects.filter(subscription=subscription).exists()
        ):
            raise GoEscrowConflict("Legacy Flex balance requires separate reconciliation.")
        old=WorkspaceGoAllocation.objects.select_for_update().filter(
            workspace_id=purchase.workspace_id,subscription=subscription,source="flex",
        ).order_by("-month","-epoch").first()
        row=EventPlanLegacyReservation.objects.create(
            workspace_id=purchase.workspace_id,subscription=subscription,
            transition_purchase=purchase,target_id=target_id,
            legacy_allocation=old,units=balance,balance_before=balance,balance_after=0,
            legacy_allocated=old.units if old else None,
            legacy_consumed=old.consumed if old else None,reserved_at=timezone.now(),
        )
        row.refresh_from_db()
        result.append(row)
    return result


def _publish_lot(cursor, purchase, target_id, project_ids, legacy=None):
    lot_id=uuid4()
    policy,kind,units=(
        ("event-v1","flex",legacy.units) if legacy
        else (purchase.payload_policy,purchase.plan_code,purchase.credit_units)
    )
    terms,digest=(
        (legacy.terms_sha256,legacy.reservation_digest) if legacy
        else (purchase.quote.terms_digest,purchase.activation_digest)
    )
    cursor.execute(
        """INSERT INTO hookstride_data.event_plan_meter_lots
           (lot_id,workspace_id,target_id,purchase_id,source_reservation_id,kind,policy,
            terms_sha256,runtime_manifest_digest,activation_digest,allocated,
            activated_at,period_ends_at)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (lot_id,purchase.workspace_id,target_id,None if legacy else purchase.pk,
         legacy.pk if legacy else None,kind,policy,terms,
         purchase.quote.policy.runtime_manifest_digest,digest,units,purchase.activated_at,
         None if legacy else purchase.period_ends_at),
    )
    for project_id in project_ids:
        cursor.execute(
            """INSERT INTO hookstride_data.event_plan_meter_projects
               (lot_id,workspace_id,project_id) VALUES(%s,%s,%s)""",
            (lot_id,purchase.workspace_id,project_id),
        )
    cursor.execute(
        """UPDATE hookstride_data.event_plan_meter_lots SET published_at=activated_at,
           authority_until=least(clock_timestamp()+interval '90 seconds',
                                 coalesce(period_ends_at,'infinity'::timestamptz))
           WHERE lot_id=%s""",(lot_id,),
    )
    return lot_id


@transaction.atomic(durable=True)
def activate_paid_event_plan(*, workspace_id, purchase_id, target_id, prepare_delivery=None):
    """Exact source and target commit together or neither; owner-only rehearsal."""
    workspace_id,purchase_id,target_id=map(UUID,map(str,(workspace_id,purchase_id,target_id)))
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='2s'")
        cursor.execute("SET LOCAL statement_timeout='10s'")
        cursor.execute("SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton")
        if cursor.fetchone()!=(target_id,):
            raise GoEscrowConflict("Exact same-database target unavailable.")
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"hookstride-go-escrow:{workspace_id}",),
        )
        lock_workspace(workspace_id,require_active=True)
        if not EventPlanPurchase.objects.select_for_update().filter(
            pk=purchase_id,workspace_id=workspace_id,
        ).exists():
            raise GoEscrowConflict("Exact pending paid event purchase unavailable.")
        purchase=verified_event_plan_purchase(workspace_id,purchase_id)
        if (
            purchase is None or purchase.activated_at is not None
            or purchase.activation_review_at is not None or purchase.seal_requested_at is not None
        ):
            raise GoEscrowConflict("Exact pending paid event purchase unavailable.")
        project=Project.objects.select_related("account","subscription").get(
            pk=purchase.quote.project_id,account_id=workspace_id,
            environment=Project.Environment.PRODUCTION,
        )
        now=timezone.now()
        if not event_plan_eligible(project,purchase.plan_code,now,pending_purchase_id=purchase.pk):
            raise GoEscrowConflict("Existing commercial authority prevents transition.")
        # A funded old Team period cannot be reinterpreted as new payload units.
        if (
            active_paid_subscriptions(workspace_id,now=now).filter(plan_code="team").exists()
            or ProjectSubscription.objects.filter(
                project__account_id=workspace_id,
                project__environment=Project.Environment.PRODUCTION,
                plan_code="team",current_period_end__gt=now,
            ).exists()
        ):
            raise GoEscrowConflict("The legacy Team period retains its funded terms.")
        if not activation_runtime_ready(purchase,target_id):
            raise GoEscrowConflict("Complete event-plan target readiness unavailable.")
        cursor.execute(
            "SELECT hookstride_data.event_plan_effective_project_limit(%s,%s)",
            (workspace_id,target_id),
        )
        effective_limit=max(purchase.project_limit,cursor.fetchone()[0])
        project_ids=list(Project.objects.select_for_update().filter(
            account_id=workspace_id,is_active=True,environment=Project.Environment.PRODUCTION,
        ).order_by("pk").values_list("pk",flat=True)[:effective_limit+1])
        if not 0<len(project_ids)<=effective_limit:
            raise GoEscrowConflict("Exact project roster outside purchased capacity.")
        receipts=_settle_previous_grants(cursor,workspace_id,target_id)
        legacy=_reserve_old_flex(purchase,target_id)
        from .event_plan_free import seal_free_for_paid

        seal_free_for_paid(cursor,workspace_id,target_id,purchase.pk)
        # The same transaction fences older Django admission permanently before
        # any paid target lot may be published. Existing handoff epochs persist.
        for project_id in project_ids:
            Project.objects.filter(
                pk=project_id,account_id=workspace_id,django_admission_epoch__isnull=True,
            ).update(django_admission_epoch=uuid4())
        cursor.execute("SELECT clock_timestamp()")
        started=cursor.fetchone()[0]
        if not purchase.verified_at<=started<purchase.activation_deadline:
            raise GoEscrowConflict("Paid activation window expired.")
        purchase.activated_at=started
        if purchase.plan_code=="team":
            purchase.period_starts_at=started
            purchase.period_ends_at=started+timedelta(days=30)
        evidence={
            "purchase":str(purchase.pk),"workspace":str(workspace_id),"target":str(target_id),
            "terms":purchase.quote.terms_digest,
            "manifest":purchase.quote.policy.runtime_manifest_digest,
            "start":started.isoformat(),"projects":list(map(str,project_ids)),
            "legacy_receipts":receipts,
            "legacy_reservations":[item.reservation_digest for item in legacy],
        }
        purchase.activation_digest=hashlib.sha256(
            json.dumps(evidence,sort_keys=True,separators=(",",":")).encode(),
        ).hexdigest()
        purchase.save(update_fields=[
            "activated_at","period_starts_at","period_ends_at","activation_digest",
        ])
        _publish_lot(cursor,purchase,target_id,project_ids)
        for row in legacy:
            _publish_lot(cursor,purchase,target_id,project_ids,row)
        from .paid_activation_configuration import finish_paid_activation_configuration

        finish_paid_activation_configuration(
            cursor,workspace_id,target_id,purchase.quote.policy.runtime_manifest_digest,
            prepare_delivery,
        )
        # Wake existing held receipts in the same durable activation transaction.
        # The earlier dormant source-only rehearsal has no hold scheduler.
        cursor.execute(
            "SELECT to_regprocedure('hookstride_data.wake_event_plan_holds(uuid,uuid)')",
        )
        if cursor.fetchone()[0] is not None:
            cursor.execute(
                "SELECT hookstride_data.wake_event_plan_holds(%s,%s)",
                (workspace_id,target_id),
            )
        return purchase
