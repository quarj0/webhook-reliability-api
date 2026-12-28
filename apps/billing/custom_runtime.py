"""Dormant same-database Custom source/target activation proof.

Actual runtime and independently verified payment policy are required.
No provider request occurs inside the source activation transaction.
"""
import hashlib
import json
from datetime import timedelta
from uuid import UUID

from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Project

from .custom_eligibility import custom_commercial_eligible, expired_self_service_contract
from .custom_periods import active_custom_period, pending_custom_period
from .go_escrow import GoEscrowConflict, _settle_locked, _target_usage, _usage_matches_grant
from .models import (
    CustomGoPeriodAllocation,
    CustomWorkspacePeriod,
    WorkspaceEnterpriseContract,
    WorkspaceGoAllocation,
)
from .renewal import clear_renewal
from .workspace_entitlements import lock_workspace


def checkout_runtime_ready(project, policy, selection):
    from .payment_sandbox_evidence import sandbox_policy_valid
    from .runtime_preflight import runtime_preflight

    if (
        not sandbox_policy_valid(policy)
        or not isinstance(selection,dict) or selection.get("plan")!="custom"
    ):
        return False
    return runtime_preflight(
        project.account_id,policy.runtime_manifest_digest,selection.get("workspace_projects"),
        project_id=project.pk,plan="custom",transfer_legacy=True,
    )


def activation_runtime_ready(period, allocation):
    from .payment_sandbox_evidence import sandbox_policy_valid
    from .runtime_preflight import runtime_preflight

    policy=period.quote.policy
    if (
        not sandbox_policy_valid(policy,require_current_gateway=False)
        or period.starts_at is not None
        or allocation.runtime_manifest_digest!=policy.runtime_manifest_digest
        or allocation.workspace_id!=period.workspace_id or allocation.period_id!=period.pk
    ):
        return False
    return runtime_preflight(
        period.workspace_id,policy.runtime_manifest_digest,period.project_limit,
        target_id=allocation.target_id,project_id=period.quote.project_id,plan="custom",
        transfer_legacy=True,
    )


def paid_period_runtime_ready(period):
    from .runtime_preflight import runtime_preflight

    if not paid_period_activation_confirmed(period) or period.ends_at<=timezone.now():
        return False
    allocation=CustomGoPeriodAllocation.objects.filter(
        period_id=period.pk,workspace_id=period.workspace_id,
        activation_confirmed_at=period.starts_at,reconciled_at__isnull=True,
        seal_requested_at__isnull=True,cancelled_at__isnull=True,
    ).first()
    if allocation is None:
        return False
    try:
        with transaction.atomic(),connection.cursor() as cursor:
            cursor.execute(
                """SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
                   WHERE g.period_id=%s AND g.workspace_id=%s AND g.target_id=%s
                     AND g.runtime_manifest_digest=%s AND g.sealed_at IS NULL
                     AND g.published_at=g.starts_at AND g.authority_until>clock_timestamp()
                     AND hookstride_data.custom_scope_paid_source(
                       g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest))""",
                (period.pk,period.workspace_id,allocation.target_id,allocation.runtime_manifest_digest),
            )
            if cursor.fetchone()!=(True,):
                return False
            return runtime_preflight(
                period.workspace_id,allocation.runtime_manifest_digest,period.project_limit,
                target_id=allocation.target_id,plan="custom",current_only=True,
            )
    except DatabaseError:
        return False


def paid_period_activation_confirmed(period):
    """Historical source timestamp alone is not proof of the target grant."""
    if not period.starts_at or not period.contract_id or not period.activation_digest:
        return False
    allocation = CustomGoPeriodAllocation.objects.filter(
        period_id=period.pk, workspace_id=period.workspace_id,
        activation_confirmed_at=period.starts_at, activation_digest=period.activation_digest,
        units=period.credit_units,
    ).first()
    if (
        allocation is None or allocation.terms_digest != period.quote.terms_digest
        or allocation.runtime_manifest_digest != period.quote.policy.runtime_manifest_digest
    ):
        return False
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                """SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
                   JOIN hookstride_data.workspace_escrow_authority a
                     ON a.singleton AND a.id=g.target_id
                   WHERE g.period_id=%s AND g.workspace_id=%s AND g.target_id=%s
                     AND g.billing_record_id=%s AND g.contract_id=%s
                     AND g.starts_at=%s AND g.ends_at=%s AND g.published_at=g.starts_at
                     AND g.allocated=%s AND g.project_limit=%s AND g.retention_days=%s
                     AND g.delivery_capacity_per_second=%s AND g.payload_policy=%s
                     AND g.terms_sha256=%s AND g.runtime_manifest_digest=%s
                     AND g.activation_digest=%s)""",
                (period.pk, period.workspace_id, allocation.target_id, period.record_id,
                 period.contract_id, period.starts_at, period.ends_at, period.credit_units,
                 period.project_limit, period.retention_days, period.delivery_capacity_per_second,
                 period.payload_policy, allocation.terms_digest, allocation.runtime_manifest_digest,
                 period.activation_digest),
            )
            return cursor.fetchone()[0] is True
    except DatabaseError:
        return False



def custom_workspace_active_terms(workspace_id):
    """Exact paid commercial terms; never infer them from a legacy subscription.

    Missing target proof remains unavailable. A short publisher lease outage
    does not change the purchased plan. Runtime availability remains false
    unless the complete role/route/hold/replay/poll contract is commissioned.
    """
    period = active_custom_period(workspace_id)
    if period is None:
        return None
    allocation = CustomGoPeriodAllocation.objects.filter(
        period_id=period.pk, workspace_id=workspace_id, reconciled_at__isnull=True,
        activation_confirmed_at=period.starts_at, activation_digest=period.activation_digest,
    ).first()
    if allocation is None or not paid_period_activation_confirmed(period):
        return None
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                """SELECT g.consumed,g.allocated-g.consumed
                    FROM hookstride_data.custom_period_grants g
                    JOIN hookstride_data.workspace_escrow_authority target
                        ON target.singleton AND target.id=g.target_id
                    JOIN public.billing_customworkspaceperiod p
                        ON p.id=g.period_id AND p.workspace_id=g.workspace_id
                    JOIN public.billing_customgoperiodallocation a
                        ON a.period_id=p.id AND a.workspace_id=p.workspace_id
                    JOIN public.billing_customcheckoutquote q
                        ON q.id=p.quote_id AND q.workspace_id=p.workspace_id
                    JOIN public.billing_customcheckoutpolicy policy ON policy.id=q.policy_id
                    JOIN public.billing_workspaceenterprisecontract c ON c.id=p.contract_id
                    JOIN public.controlplane_billingrecord r ON r.id=p.record_id
                    JOIN public.controlplane_projectsubscription sub ON sub.id=r.subscription_id
                    JOIN public.webhooks_project pay ON pay.id=sub.project_id
                    JOIN public.webhooks_account w ON w.id=p.workspace_id
                    WHERE g.period_id=%s AND g.workspace_id=%s AND g.target_id=%s
                    AND g.allocated=%s AND g.consumed BETWEEN 0 AND g.allocated
                    AND g.sealed_at IS NULL AND g.published_at=g.starts_at
                    AND g.starts_at<=clock_timestamp() AND g.ends_at>clock_timestamp()
                    AND p.starts_at=g.starts_at AND p.ends_at=g.ends_at
                    AND p.revoked_at IS NULL AND p.activation_review_at IS NULL AND w.is_active
                    AND p.activation_digest=g.activation_digest
                    AND a.activation_confirmed_at=p.starts_at
                    AND a.activation_digest=p.activation_digest
                    AND a.target_id=g.target_id AND a.terms_digest=q.terms_digest
                    AND q.terms_digest=g.terms_sha256
                    AND a.runtime_manifest_digest=g.runtime_manifest_digest
                    AND policy.runtime_manifest_digest=g.runtime_manifest_digest
                    AND policy.revoked_at IS NULL
                    AND a.reconciled_at IS NULL AND a.seal_requested_at IS NULL
                    AND p.contract_id=g.contract_id AND p.record_id=g.billing_record_id
                    AND p.credit_units=g.allocated AND p.project_limit=g.project_limit
                    AND p.retention_days=g.retention_days
                    AND p.delivery_capacity_per_second=g.delivery_capacity_per_second
                    AND p.payload_policy=g.payload_policy
                    AND c.workspace_id=p.workspace_id AND c.status='approved'
                    AND c.valid_from=p.starts_at AND c.valid_until=p.ends_at
                    AND c.retention_days=p.retention_days
                    AND c.approved_at=p.starts_at AND c.reference='self-service-custom:'||q.id::text
                    AND r.status='succeeded' AND r.provider_status='success'
                    AND r.plan_code='custom'
                    AND r.provider='direct' AND r.amount_minor=q.amount_minor
                    AND r.currency=q.currency
                    AND pay.account_id=p.workspace_id AND pay.id=q.project_id
                    AND pay.environment='production'
                    AND NOT hookstride_data.custom_conflicting_event_plan_lot(g.workspace_id)
                    AND NOT EXISTS(SELECT FROM hookstride_data.workspace_intake_grants old
                        WHERE old.workspace_id=g.workspace_id AND old.sealed_at IS NULL)
                    FOR SHARE OF g,target,p,a,q,policy,c,r,sub,pay,w NOWAIT""",
                (period.pk, workspace_id, allocation.target_id, period.credit_units),
            )
            balance = cursor.fetchone()
            if balance is None:
                return None
    except DatabaseError:
        return None
    return {
        "period_id": period.pk,
        "project_limit": period.project_limit,
        "credit_units": period.credit_units,
        "consumed_units": balance[0],
        "remaining_units": balance[1],
        "retention_days": period.retention_days,
        "delivery_capacity_per_second": period.delivery_capacity_per_second,
        "starts_at": period.starts_at,
        "ends_at": period.ends_at,
        "payload_policy": period.payload_policy,
        "runtime_available": paid_period_runtime_ready(period),
    }


def custom_workspace_resource_plan(workspace_id):
    """Commercial scope only; pending checkout cannot interrupt existing Free."""
    terms = custom_workspace_active_terms(workspace_id)
    if terms is not None:
        return "custom", terms["project_limit"]
    history = CustomWorkspacePeriod.objects.filter(
        workspace_id=workspace_id, starts_at__isnull=False,
    )
    if not history.exists():
        return None
    if history.filter(revoked_at__isnull=True, ends_at__gt=timezone.now()).exists():
        return "unavailable", None
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            if _prior_custom_financially_closed(cursor, workspace_id, None, started_only=True):
                return None
    except DatabaseError:
        pass
    return "unavailable", None


def legacy_purchase_allowed(workspace_id):
    # This dormant foundation has no exact financial settlement/erasure
    # witness. No source timestamp alone can reopen legacy purchase paths.
    return not CustomWorkspacePeriod.objects.filter(workspace_id=workspace_id).exists()


def legacy_intake_allowed(workspace_id):
    """Pending payment alone must not interrupt the existing Free intake."""
    if not CustomWorkspacePeriod.objects.filter(workspace_id=workspace_id).exists():
        return True
    return not (
        active_custom_period(workspace_id)
        or CustomWorkspacePeriod.objects.filter(
            workspace_id=workspace_id, starts_at__isnull=False,
        ).exists()
        or CustomGoPeriodAllocation.objects.filter(
            workspace_id=workspace_id, activation_confirmed_at__isnull=False,
        ).exists()
    )


def _pending(workspace_id, period_id):
    row = pending_custom_period(workspace_id)
    if (
        row is None or row.pk != period_id or row.activation_review_at is not None
        or row.activation_deadline <= timezone.now() or row.quote.policy.revoked_at is not None
    ):
        raise GoEscrowConflict("Exact pending paid Custom period unavailable.")
    return row


def _scope(workspace_id, limit):
    ids = [str(pk) for pk in Project.objects.filter(
        account_id=workspace_id, is_active=True, environment=Project.Environment.PRODUCTION,
    ).order_by("pk").values_list("pk", flat=True)[:limit + 1]]
    if not 0 < len(ids) <= limit:
        raise GoEscrowConflict("Custom project scope is outside purchased capacity.")
    return ids


def _same_target(cursor, expected):
    cursor.execute("SET LOCAL lock_timeout='2s'")
    cursor.execute("SET LOCAL statement_timeout='5s'")
    cursor.execute("SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton")
    row = cursor.fetchone()
    if row is None or row[0] != expected:
        raise GoEscrowConflict("The same-database Custom target must be verified.")


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _prior_custom_financially_closed(cursor, workspace_id, period_id, *, started_only=False):
    prior = CustomWorkspacePeriod.objects.filter(workspace_id=workspace_id).exclude(
        pk=period_id
    )
    if started_only:
        prior = prior.filter(starts_at__isnull=False)
    last = None
    while True:
        page = prior if last is None else prior.filter(pk__gt=last)
        rows = list(page.order_by("pk").values_list("pk", "starts_at")[:100])
        if not rows:
            return True
        for old_id, started in rows:
            if started is None:
                from .custom_pending_cancellation import assert_pending_cancellation
                from .models import CustomPendingCancellation

                cancellation = CustomPendingCancellation.objects.filter(
                    period_id=old_id,
                    workspace_id=workspace_id,
                ).first()
                if cancellation is None:
                    return False
                assert_pending_cancellation(cursor, cancellation, finalized=True)
                continue
            cursor.execute(
                """SELECT hookstride_data.custom_assert_financial_reconciliation(
                    period_id,workspace_id,target_id,terms_digest,runtime_manifest_digest,
                    activation_digest,seal_requested_at,sealed_at,consumed,project_usage,reconciled_at)
                    FROM public.billing_customgoperiodallocation
                    WHERE period_id=%s AND workspace_id=%s AND reconciled_at IS NOT NULL""",
                (old_id, workspace_id),
            )
            if cursor.fetchone() is None:
                return False
        last = rows[-1][0]


@transaction.atomic(durable=True)
def reserve_pending_custom_period(*, workspace_id, period_id, target_id):
    return _reserve_pending_custom_period_locked(
        workspace_id=workspace_id,period_id=period_id,target_id=target_id,
    )


def _reserve_pending_custom_period_locked(*, workspace_id, period_id, target_id):
    if not connection.in_atomic_block:
        raise GoEscrowConflict("Custom source reservation requires a transaction.")
    workspace_id, period_id, target_id = map(UUID, map(str, (workspace_id, period_id, target_id)))
    if not target_id.int:
        raise GoEscrowConflict("A pinned Custom target is required.")
    lock_workspace(workspace_id, require_active=True)
    period = _pending(workspace_id, period_id)
    with connection.cursor() as cursor:
        _same_target(cursor, target_id)
    if WorkspaceGoAllocation.objects.filter(
        workspace_id=workspace_id, consumed__isnull=True,
    ).exclude(source=WorkspaceGoAllocation.Source.FREE, target_id=target_id).exists():
        raise GoEscrowConflict("Paid or unbound legacy grant requires exact reconciliation.")
    with connection.cursor() as cursor:
        if not _prior_custom_financially_closed(cursor, workspace_id, period_id):
            raise GoEscrowConflict(
                "Prior Custom period requires independently sealed reconciliation.",
            )
    fields = {
        "workspace_id": workspace_id, "target_id": target_id,
        "terms_digest": period.quote.terms_digest,
        "runtime_manifest_digest": period.quote.policy.runtime_manifest_digest,
        "project_ids": _scope(workspace_id, period.project_limit), "units": period.credit_units,
    }
    allocation, created = CustomGoPeriodAllocation.objects.get_or_create(
        period_id=period_id, defaults=fields,
    )
    if not created and (
        any(getattr(allocation, key) != value for key, value in fields.items())
        or allocation.reconciled_at is not None or allocation.seal_requested_at is not None
        or allocation.cancelled_at is not None
    ):
        raise GoEscrowConflict("The immutable Custom reservation differs from this handoff.")
    return allocation


@transaction.atomic
def request_custom_seal(*, workspace_id, period_id):
    lock_workspace(workspace_id)
    if not CustomWorkspacePeriod.objects.filter(workspace_id=workspace_id, pk=period_id).exists():
        raise GoEscrowConflict("Exact Custom period unavailable.")
    row = CustomGoPeriodAllocation.objects.filter(
        workspace_id=workspace_id, period_id=period_id,
    ).first()
    if row is not None and row.seal_requested_at is None:
        row.seal_requested_at = timezone.now()
        row.save(update_fields=["seal_requested_at"])
    return row


def _read_preparation(cursor, period, allocation):
    cursor.execute(
        """SELECT workspace_id,target_id,billing_record_id,project_ids,allocated,
           project_limit,retention_days,delivery_capacity_per_second,payload_policy,
           terms_sha256,runtime_manifest_digest,prepared_at,expires_at,clock_timestamp()
           FROM hookstride_data.custom_period_preparations WHERE period_id=%s FOR SHARE""",
        (period.pk,),
    )
    row = cursor.fetchone()
    expected = (
        allocation.workspace_id, allocation.target_id, period.record_id,
        [UUID(pk) for pk in allocation.project_ids], allocation.units, period.project_limit,
        period.retention_days, period.delivery_capacity_per_second, period.payload_policy,
        allocation.terms_digest, allocation.runtime_manifest_digest,
    )
    if row is None or tuple(row[:11]) != expected or not (
        row[11] <= row[13] < row[12] <= period.activation_deadline
    ):
        raise GoEscrowConflict("Exact target preparation is stale or differs from source.")
    prepared, expires, _ = row[11:]
    digest = _digest({
        "period": str(period.pk), "workspace": str(allocation.workspace_id),
        "target": str(allocation.target_id), "record": str(period.record_id),
        "projects": allocation.project_ids, "units": allocation.units,
        "project_limit": period.project_limit, "retention_days": period.retention_days,
        "rate": period.delivery_capacity_per_second, "payload": period.payload_policy,
        "terms": allocation.terms_digest, "runtime": allocation.runtime_manifest_digest,
        "prepared_at": prepared.isoformat(), "expires_at": expires.isoformat(),
    })
    return prepared, expires, digest


def _settle_old_free(cursor, allocation):
    rows = list(WorkspaceGoAllocation.objects.select_for_update().filter(
        workspace_id=allocation.workspace_id, consumed__isnull=True,
    ).order_by("month")[:13])
    if len(rows) > 12:
        raise GoEscrowConflict("Legacy reservation history requires bounded reconciliation.")
    cursor.execute(
        """SELECT allocation_id,month,allocation_epoch,allocated,expires_at,consumed
           FROM hookstride_data.workspace_intake_grants
           WHERE workspace_id=%s AND sealed_at IS NULL ORDER BY month LIMIT 13 FOR UPDATE""",
        (allocation.workspace_id,),
    )
    targets = cursor.fetchall()
    if len(rows) != len(targets):
        raise GoEscrowConflict("Current legacy target and source reservations differ.")
    receipts = []
    for old, target in zip(rows, targets, strict=True):
        if (
            old.source != WorkspaceGoAllocation.Source.FREE or old.target_id != allocation.target_id
            or old.refund_seal_requested_at is not None
            or target[:5] != (old.pk, old.month, old.epoch, old.units, old.expires_at)
        ):
            raise GoEscrowConflict("Legacy reservation requires exact Free reconciliation.")
        cursor.execute(
            "SELECT project_id FROM hookstride_data.workspace_intake_grant_projects "
            "WHERE allocation_id=%s", (old.pk,),
        )
        if {str(pid) for (pid,) in cursor} != set(old.project_ids):
            raise GoEscrowConflict("Legacy project scope differs from its source.")
        consumed, usage = target[5], _target_usage(cursor, old.workspace_id, old.month)
        if not _usage_matches_grant(old, consumed, usage):
            raise GoEscrowConflict("Legacy target consumption differs from source scope.")
        cursor.execute(
            """UPDATE hookstride_data.workspace_intake_grants SET sealed_at=clock_timestamp()
               WHERE workspace_id=%s AND month=%s AND allocation_id=%s AND sealed_at IS NULL""",
            (old.workspace_id, old.month, old.pk),
        )
        if cursor.rowcount != 1:
            raise GoEscrowConflict("Legacy grant changed during atomic transition.")
        cursor.execute("SELECT clock_timestamp()")
        _settle_locked(old.workspace_id, old.pk, consumed, usage, observed_at=cursor.fetchone()[0])
        receipts.append({"allocation": str(old.pk), "consumed": consumed, "usage": usage})
    return receipts


def _publish_same_database_grant(cursor, period, allocation, started, end, contract, digest):
    cursor.execute(
        """INSERT INTO hookstride_data.custom_period_grants
           (period_id,workspace_id,target_id,billing_record_id,contract_id,starts_at,ends_at,
            allocated,project_limit,retention_days,delivery_capacity_per_second,payload_policy,
            terms_sha256,runtime_manifest_digest,activation_digest)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (period.pk, allocation.workspace_id, allocation.target_id, period.record_id, contract.pk,
         started, end, allocation.units, period.project_limit, period.retention_days,
         period.delivery_capacity_per_second, period.payload_policy, allocation.terms_digest,
         allocation.runtime_manifest_digest, digest),
    )
    cursor.executemany(
        """INSERT INTO hookstride_data.custom_period_projects(period_id,workspace_id,project_id)
           VALUES(%s,%s,%s)""",
        [(period.pk, allocation.workspace_id, UUID(pid)) for pid in allocation.project_ids],
    )
    cursor.execute(
        """UPDATE hookstride_data.custom_period_grants SET published_at=%s,
           authority_until=least(%s::timestamptz,clock_timestamp()+interval '90 seconds')
           WHERE period_id=%s AND published_at IS NULL AND sealed_at IS NULL""",
        (started, end, period.pk),
    )
    if cursor.rowcount != 1:
        raise GoEscrowConflict("Custom target publication did not commit exact authority.")


@transaction.atomic(durable=True)
def activate_paid_custom_period(*, workspace_id, period_id, target_id=None, prepare_delivery=None):
    """Same-DB paid activation; optionally prepare and activate atomically.

    The explicit pinned target selects new internal orchestration, never a
    customer input. Historical existing preparations retain their terms.
    """
    workspace_id, period_id = UUID(str(workspace_id)), UUID(str(period_id))
    row = CustomGoPeriodAllocation.objects.filter(
        workspace_id=workspace_id,period_id=period_id,
    ).first()
    requested_target = UUID(str(target_id)) if target_id is not None else None
    pinned_target = row.target_id if row is not None else requested_target
    if pinned_target is None or (requested_target is not None and requested_target!=pinned_target):
        raise GoEscrowConflict("Exact Custom target reservation unavailable.")
    with connection.cursor() as cursor:
        _same_target(cursor, pinned_target)
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"hookstride-go-escrow:{workspace_id}",),
        )
        lock_workspace(workspace_id, require_active=True)
        period = _pending(workspace_id, period_id)
        if row is None:
            # The reservation, preparation, source clock, prior Free seal
            # and exact target grant commit together. Any failure leaves no
            # orphan immutable preparation or prematurely started paid time.
            row=_reserve_pending_custom_period_locked(
                workspace_id=workspace_id,period_id=period_id,target_id=pinned_target,
            )
        else:
            row.refresh_from_db()
        if row.target_id!=pinned_target:
            raise GoEscrowConflict("Exact Custom target reservation unavailable.")
        if (row.seal_requested_at or row.reconciled_at
                or row.activation_confirmed_at or row.cancelled_at):
            raise GoEscrowConflict("Custom allocation already stopped or transitioned.")
        if _scope(workspace_id, period.project_limit) != row.project_ids:
            raise GoEscrowConflict("Prepared project scope changed.")
        now = timezone.now()
        project = Project.objects.select_related("account", "subscription").get(
            pk=period.quote.project_id, account_id=workspace_id,
            environment=Project.Environment.PRODUCTION,
        )
        if not custom_commercial_eligible(project, now, pending_period_id=period.pk):
            raise GoEscrowConflict("Existing commercial authority prevents transition.")
        if not _prior_custom_financially_closed(cursor, workspace_id, period_id):
            raise GoEscrowConflict("Historical Custom settlement witness unavailable.")
        expired = expired_self_service_contract(workspace_id, now)
        if not activation_runtime_ready(period, row):
            raise GoEscrowConflict("Full pending Custom runtime readiness unavailable.")
        if requested_target is not None:
            cursor.execute(
                """INSERT INTO hookstride_data.custom_period_preparations
                   (period_id,workspace_id,target_id,billing_record_id,project_ids,allocated,
                    project_limit,retention_days,delivery_capacity_per_second,payload_policy,
                    terms_sha256,runtime_manifest_digest,expires_at)
                   VALUES(%s,%s,%s,%s,%s::uuid[],%s,%s,%s,%s,%s,%s,%s,
                          least(clock_timestamp()+interval '90 seconds',%s))
                   ON CONFLICT(period_id) DO NOTHING""",
                (period.pk,workspace_id,pinned_target,period.record_id,row.project_ids,row.units,
                 period.project_limit,period.retention_days,period.delivery_capacity_per_second,
                 period.payload_policy,row.terms_digest,row.runtime_manifest_digest,
                 period.activation_deadline),
            )
            # Existing preparations are immutable and still must match the
            # complete exact source terms; never overwrite expired history.
        prepared, expires, prep_digest = _read_preparation(cursor, period, row)
        receipts = _settle_old_free(cursor, row)
        cursor.execute("SELECT to_regclass('public.billing_eventplanfreeperiod')")
        free_transition = None
        if cursor.fetchone()[0] is not None:
            # The optional sibling source authority is never inferred when
            # present: the exact reviewed reciprocal transition must exist.
            from .event_plan_free import seal_free_for_custom

            free_transition = seal_free_for_custom(cursor,workspace_id,row.target_id,period_id)
        if expired is not None:
            changed = WorkspaceEnterpriseContract.objects.filter(
                pk=expired.pk,workspace_id=workspace_id,
                status=WorkspaceEnterpriseContract.Status.APPROVED,valid_until__lte=now,
            ).update(status=WorkspaceEnterpriseContract.Status.SUPERSEDED,status_changed_at=now)
            if changed != 1:
                raise GoEscrowConflict("Exact expired Custom agreement changed.")
        # Existing hold admission takes a share lock on the very legacy grant
        # rows now sealed under our exclusive lock. This final read sees any
        # old hold committed before the seal. A held-but-logically-expired row
        # must finish its existing scrub/notice transaction first too.
        cursor.execute(
            "SELECT EXISTS(SELECT FROM hookstride_data.credit_holds "
            "WHERE workspace_id=%s AND state='held')", (workspace_id,),
        )
        if cursor.fetchone()[0]:
            raise GoEscrowConflict("Resolve existing credit holds under their original terms.")
        cursor.execute("SELECT clock_timestamp()")
        started = cursor.fetchone()[0]
        if not period.verified_at <= started < min(expires, period.activation_deadline):
            raise GoEscrowConflict("Paid activation window expired.")
        end = started + timedelta(days=30)
        contract = WorkspaceEnterpriseContract.objects.create(
            workspace_id=workspace_id, reference=f"self-service-custom:{period.quote_id}",
            valid_from=started, valid_until=end, approved_at=started,
            retention_days=period.retention_days,
        )
        digest = _digest({
            "preparation": prep_digest, "period": str(period.pk), "contract": str(contract.pk),
            "start": started.isoformat(), "end": end.isoformat(), "legacy_receipts": receipts,
            "versioned_free_transition": free_transition,
        })
        period.contract = contract
        period.starts_at, period.ends_at, period.activation_digest = started, end, digest
        period.save(update_fields=["contract", "starts_at", "ends_at", "activation_digest"])
        _publish_same_database_grant(cursor, period, row, started, end, contract, digest)
        sub = ProjectSubscription.objects.select_for_update().get(
            pk=period.record.subscription_id, project__account_id=workspace_id,
            project__environment=Project.Environment.PRODUCTION,
        )
        sub.plan_code, sub.provider, sub.status = "custom", "direct", "active"
        sub.current_period_end = end
        clear_renewal(sub)
        sub.save(update_fields=[
            "plan_code", "provider", "status", "current_period_end", "metadata", "updated_at",
        ])
        row.prepared_at, row.preparation_expires_at, row.preparation_digest = (
            prepared, expires, prep_digest,
        )
        row.activation_confirmed_at, row.activation_digest = started, digest
        row.save(update_fields=[
            "prepared_at", "preparation_expires_at", "preparation_digest",
            "activation_confirmed_at", "activation_digest",
        ])
        from .paid_activation_configuration import finish_paid_activation_configuration

        finish_paid_activation_configuration(
            cursor,workspace_id,row.target_id,row.runtime_manifest_digest,prepare_delivery,
        )
        cursor.execute("SELECT to_regprocedure('hookstride_data.wake_event_plan_holds(uuid,uuid)')")
        if cursor.fetchone()[0] is not None:
            cursor.execute("SELECT hookstride_data.wake_event_plan_holds(%s,%s)",
                           (workspace_id,row.target_id))
        return row


