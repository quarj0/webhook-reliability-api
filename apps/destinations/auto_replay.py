"""Keep customer preference separate from commercial and worker eligibility."""

from django.db.models import Q

from apps.billing.plan_policy import FEATURE_PLANS
from apps.billing.workspace_entitlements import effective_resource_plan, workspace_entitlement
from apps.events.go_history import uses_go_history


def eligible_for_auto_replay(project, *, pilot_allowed=None):
    if (
        not project.is_active or not uses_go_history(project)
        or effective_resource_plan(project.account_id) not in FEATURE_PLANS["advanced_recovery"]
    ):
        return False
    if pilot_allowed is None:
        from apps.controlplane.go_project_sync import go_pilot_disabled_reason

        pilot_allowed = (
            project.account.is_active
            and go_pilot_disabled_reason(project) is None
            and workspace_entitlement(project).monthly_limit is not None
        )
    return pilot_allowed


def replay_epochs(destinations, *, available):
    if not available:
        return {}
    # Explicit Off and rows written by a pre-migration app have no active
    # policy. A new, unset destination inherits the eligible plan default.
    return dict(
        destinations.filter(Q(auto_replay_preference=True) | Q(auto_replay_preference__isnull=True))
        .exclude(auto_replay_epoch=None)
        .values_list("id", "auto_replay_epoch")
    )
