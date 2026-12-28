"""Read-only exact workspace credit bands; no legacy expiry guesses or payment mutation."""

from django.db import DatabaseError, connection, transaction
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from .custom_runtime import custom_workspace_active_terms, custom_workspace_resource_plan
from .event_plan_runtime import versioned_workspace_resource_plan
from .models import (
    CustomGoPeriodAllocation,
    CustomWorkspacePeriod,
    EventPlanFreePeriod,
    EventPlanPurchase,
)
from .payment_intents_api import PaymentIntentBase
from .session_authority import locked_billing_owner


def unavailable():
    return {
        "schema_version": 2, "available": False, "plan": None,
        "runtime_available": False, "balances": None, "code": "WORKSPACE_BILLING_UNAVAILABLE",
    }


def balance_snapshot(workspace_id):
    """Separate consumed/remaining units by immutable contract and meter version."""
    custom = custom_workspace_resource_plan(workspace_id)
    standard = versioned_workspace_resource_plan(workspace_id)
    if custom is not None:
        if custom[0] != "custom" or (standard is not None and standard[0] != "unavailable"):
            return unavailable()
        terms = custom_workspace_active_terms(workspace_id)
        if terms is None or terms["project_limit"] != custom[1]:
            return unavailable()
        return {
            "schema_version": 2, "available": True, "plan": "custom",
            "runtime_available": terms["runtime_available"],
            "project_limit": terms["project_limit"], "retention_days": terms["retention_days"],
            "delivery_capacity_per_second": terms["delivery_capacity_per_second"],
            "balances": [{
                "kind": "custom", "policy": terms["payload_policy"],
                "allocated": terms["credit_units"], "consumed": terms["consumed_units"],
                "remaining": terms["remaining_units"], "starts_at": terms["starts_at"],
                "ends_at": terms["ends_at"], "rollover": False,
            }],
        }
    if standard is None:
        if CustomWorkspacePeriod.objects.filter(
            workspace_id=workspace_id, starts_at__isnull=False,
        ).exists():
            return unavailable()
        # Schema 1 remains the original purchased-account authority. Do not
        # represent legacy quotas as 64 KiB units or manufacture a new balance.
        return {
            "schema_version": 2, "available": False, "plan": None,
            "runtime_available": False, "balances": None, "code": "LEGACY_BILLING_AUTHORITY",
        }
    if standard[0] == "unavailable":
        return unavailable()
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                """SELECT l.kind,l.policy,l.allocated,l.consumed,l.activated_at,
                          l.period_ends_at,
                          hookstride_data.event_plan_meter_source_matches(l),
                          l.target_id,l.runtime_manifest_digest,l.authority_until>clock_timestamp()
                   FROM hookstride_data.event_plan_meter_lots l
                   JOIN hookstride_data.workspace_escrow_authority a
                     ON a.singleton AND a.id=l.target_id
                   WHERE l.workspace_id=%s AND l.sealed_at IS NULL
                     AND l.published_at=l.activated_at AND l.activated_at<=clock_timestamp()
                     AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
                   ORDER BY l.kind,l.activated_at,l.lot_id LIMIT 65""",
                (workspace_id,),
            )
            rows = cursor.fetchall()
    except DatabaseError:
        return unavailable()
    if not rows or len(rows) > 64:
        return unavailable()
    if any(
        valid is not True or not 0 <= consumed <= allocated
        or kind not in {"free", "flex", "team"}
        or policy not in {"event-v1", "payload-64kib-v1"}
        for kind, policy, allocated, consumed, _, _, valid, _, _, _ in rows
    ):
        return unavailable()
    kinds = {row[0] for row in rows}
    derived = "team" if "team" in kinds else "flex" if "flex" in kinds else "free"
    if derived != standard[0]:
        return unavailable()

    from .runtime_preflight import runtime_preflight

    authorities={(row[7],row[8]) for row in rows}
    runtime_available=False
    if len(authorities)==1 and all(row[9] is True for row in rows):
        target,manifest=next(iter(authorities))
        runtime_available=runtime_preflight(
            workspace_id,manifest,standard[1],target_id=target,plan=standard[0],
            current_only=True,
        )
    return {
        "schema_version": 2, "available": True, "plan": standard[0],
        "runtime_available": runtime_available, "project_limit": standard[1],
        "retention_days": {"team": 90, "flex": 30, "free": 7}[standard[0]],
        "balances": [
            {
                "kind": kind, "policy": policy, "allocated": allocated,
                "consumed": consumed, "remaining": allocated-consumed,
                "starts_at": starts, "ends_at": ends, "rollover": kind == "flex",
            }
            for kind, policy, allocated, consumed, starts, ends, _, _, _, _ in rows
        ],
    }


def has_versioned_allowance_history(workspace_id):
    """Pending payment alone must not replace the existing legacy allowance."""
    periods = EventPlanFreePeriod.objects.filter(workspace_id=workspace_id).order_by().values(
        "workspace_id",
    )
    purchases = EventPlanPurchase.objects.filter(
        workspace_id=workspace_id, activated_at__isnull=False,
    ).order_by().values("workspace_id")
    custom = CustomWorkspacePeriod.objects.filter(
        workspace_id=workspace_id, starts_at__isnull=False,
    ).order_by().values("workspace_id")
    allocations = CustomGoPeriodAllocation.objects.filter(
        workspace_id=workspace_id, activation_confirmed_at__isnull=False,
    ).order_by().values("workspace_id")
    return periods.union(purchases, custom, allocations, all=True).exists()


def dashboard_balance_snapshot(workspace_id, *, check_scope=None):
    """Read exact separated lots under the same source/target workspace fence.

    None is reserved for a workspace with no activated versioned history.
    A missing reader, busy workspace, or expired witness is unavailable, not
    an inferred zero balance or a return to schema 1.
    """
    try:
        with transaction.atomic():
            has_history = has_versioned_allowance_history(workspace_id)
    except DatabaseError:
        return unavailable()
    if not has_history:
        return None
    if connection.vendor != "postgresql":
        return unavailable()
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))",
                (f"hookstride-go-escrow:{workspace_id}",),
            )
            if cursor.fetchone() != (True,):
                return unavailable()
            cursor.execute(
                "SELECT id FROM public.webhooks_account WHERE id=%s AND is_active "
                "FOR NO KEY UPDATE NOWAIT",
                (workspace_id,),
            )
            if cursor.fetchone() != (workspace_id,):
                return unavailable()
            if check_scope is not None:
                check_scope()
            result = balance_snapshot(workspace_id)
            if not result["available"]:
                return unavailable()
            cursor.execute("SELECT clock_timestamp()")
            observed = cursor.fetchone()[0]
            if any(
                row["ends_at"] is not None and row["ends_at"] <= observed
                for row in result["balances"]
            ):
                return unavailable()
            return {**result, "observed_at": observed}
    except DatabaseError:
        return unavailable()


def dashboard_allowance_envelope(snapshot):
    """Keep historical event counters separate from purchased-unit balances."""
    from apps.webhooks.usage import current_period_start

    return {
        "schema_version": 2,
        "versioned_balance": snapshot,
        "period_start": current_period_start().isoformat(),
        "effective_plan": snapshot["plan"],
        "plan_status": "versioned" if snapshot["available"] else "unavailable",
        # Compatibility fields remain unknown; old readers must not aggregate
        # payload units together with grandfathered event-v1 lots.
        "events_accepted": None,
        "workspace_events_accepted": None,
        "workspace_go_events_reconciled": None,
        "workspace_go_events_reserved": None,
        "workspace_go_usage_observed_at": None,
        "workspace_allowance_observation_version": 2,
        "workspace_allowance_live": False,
        "workspace_allowance_observation_basis": None,
        "workspace_monthly_events": None,
        "workspace_allowance_calendar_used": None,
        "allowance_type": "versioned",
        "allowance_window": "versioned",
        "event_quota": None,
        "events_remaining": None,
        "team_periods": [],
        "flex_credits_remaining": None,
        "workspace_flex_credits_remaining": None,
    }


class VersionedWorkspaceBalanceView(PaymentIntentBase):
    @extend_schema(responses={200: dict, 503: dict})
    def get(self, request, project_id):
        with transaction.atomic():
            project = locked_billing_owner(request.user, request.auth, project_id)
            state = balance_snapshot(project.account_id)
        return Response(
            state, status=503 if state.get("code") == "WORKSPACE_BILLING_UNAVAILABLE" else 200,
        )
