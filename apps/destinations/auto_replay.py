"""Keep customer preference separate from commercial and worker eligibility."""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.billing.plan_policy import (
    AUTO_REPLAY_PLAN_LIMITS,
    AUTO_REPLAY_WINDOW_HOURS,
    auto_replay_plan_limits,
)
from apps.billing.workspace_entitlements import effective_resource_plan
from apps.destinations.models import ProjectReplayRuntime

AUTO_REPLAY_PLANS = frozenset(
    plan for plan, limits in AUTO_REPLAY_PLAN_LIMITS.items() if limits.max_replays_per_event
)


@dataclass(frozen=True)
class AutoReplayConfiguration:
    trigger: str
    max_replays_per_event: int
    window_hours: int = AUTO_REPLAY_WINDOW_HOURS


def validate_auto_replay_configuration(plan_code, trigger, max_replays):
    """Validate desired config against the canonical current workspace plan.

    This does not grant worker authority, charge quota, or publish a policy.
    Runtime support for configurable recovery must be established first.
    """
    limits = auto_replay_plan_limits(plan_code)
    if not limits.max_replays_per_event:
        raise ValidationError("Automatic replay is not included in this plan.")
    if not isinstance(trigger, str) or trigger not in limits.triggers:
        raise ValidationError({"trigger": "This recovery trigger is not included in your plan."})
    if type(max_replays) is not int or not 1 <= max_replays <= limits.max_replays_per_event:
        raise ValidationError({
            "max_replays_per_event": (
                f"Choose between 1 and {limits.max_replays_per_event} automatic replays."
            )
        })
    return AutoReplayConfiguration(trigger, max_replays)


def configured_auto_replay(endpoint, plan_code):
    """Saved configuration for a plan-aware worker projection.

    Re-evaluate on each projection, rather than trusting a historical plan
    or silently widening a downgraded destination's authority.
    """
    if not endpoint.auto_replay_enabled:
        return None
    try:
        return validate_auto_replay_configuration(
            plan_code, endpoint.auto_replay_trigger, endpoint.auto_replay_max_replays,
        )
    except ValidationError:
        return None


def runtime_replay_receipt(project, plan_code=None):
    """A fresh project-scoped readback; mere desired config is not authority."""
    plan_code = plan_code or effective_resource_plan(project.account_id)
    if (
        plan_code not in AUTO_REPLAY_PLANS or not project.is_active
        or not project.account.is_active or project.environment != "production"
        or not project.django_admission_epoch
    ):
        return None
    receipt=ProjectReplayRuntime.objects.filter(
        project=project, handoff_epoch=project.django_admission_epoch,
        plan=plan_code, verified_until__gt=timezone.now(),
    ).first()
    if receipt is None:
        return None
    if receipt.versioned_target_id is None:
        # Legacy receipts are not sufficient for an activated versioned
        # workspace, even if the same commercial plan name is unchanged.
        from apps.billing.models import (
            CustomWorkspacePeriod,
            EventPlanFreePeriod,
            EventPlanPurchase,
        )

        if (CustomWorkspacePeriod.objects.filter(
                workspace_id=project.account_id,starts_at__isnull=False,
            ).exists()
            or EventPlanPurchase.objects.filter(
                workspace_id=project.account_id,activated_at__isnull=False,
            ).exists()
            or EventPlanFreePeriod.objects.filter(workspace_id=project.account_id).exists()
        ):
            return None
        return receipt
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SELECT hookstride_data.versioned_replay_readback(%s,%s,%s,%s,%s,%s,%s)",
                           (project.pk,project.account_id,receipt.versioned_target_id,
                            receipt.handoff_epoch,receipt.versioned_generation,
                            receipt.versioned_manifest_digest,plan_code))
            expiry=cursor.fetchone()[0]
            if expiry is None or expiry<=timezone.now():
                return None
    except DatabaseError:
        return None
    return receipt


def replay_policy_identity(endpoint):
    """Bind readback to current saved preference and receiver config revisions."""
    contract = getattr(endpoint, "delivery_contract", None)
    return {
        "epoch": str(endpoint.auto_replay_epoch),
        "trigger": endpoint.auto_replay_trigger,
        "cap": endpoint.auto_replay_max_replays,
        "updated": endpoint.updated_at.isoformat(),
        "contract_updated": contract.updated_at.isoformat() if contract else None,
    }


def eligible_for_auto_replay(project):
    # Every commissioned Production tenant uses the same current plan and
    # short-lived independent worker readback. A legacy single-project pilot
    # is not a commercial entitlement or evidence of a commissioned runtime.
    return runtime_replay_receipt(project) is not None


def replay_epochs(destinations, *, available):
    if not available:
        return {}
    # Explicit Off and rows written by a pre-migration app have no active
    # policy. A new, unset destination inherits the eligible plan default.
    return dict(
        destinations.filter(
            Q(auto_replay_preference=True) | Q(auto_replay_preference__isnull=True),
            transport="http",
        )
        .exclude(auto_replay_epoch=None)
        .values_list("id", "auto_replay_epoch")
    )

