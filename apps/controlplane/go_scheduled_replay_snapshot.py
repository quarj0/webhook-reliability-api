"""Dormant trusted snapshot preparation for commissioned scheduled replay.

This helper intentionally has no sync caller. The future caller must publish the
complete snapshot transactionally with destination config and generation update.
"""
from apps.billing.plan_policy import AUTO_REPLAY_SCHEDULED
from apps.billing.workspace_entitlements import effective_resource_plan
from apps.destinations.auto_replay import configured_auto_replay


def scheduled_replay_projection(project, approved_destination_policies):
    """Return only the current Team project's explicitly scheduled destinations."""
    if not project.is_active or not project.account.is_active or project.environment != "production":
        return ()
    plan = effective_resource_plan(project.account_id)
    if plan != "team" or not approved_destination_policies:
        return ()
    result = []
    for endpoint in project.endpoints.filter(
        pk__in=approved_destination_policies,
        is_active=True,
        transport="http",
    ).order_by("pk"):
        policy = approved_destination_policies[endpoint.pk]
        if not isinstance(policy, bytes) or len(policy) != 32:
            raise ValueError("Expected a sealed destination policy digest.")
        configured = configured_auto_replay(endpoint, plan)
        if configured and configured.trigger == AUTO_REPLAY_SCHEDULED:
            result.append((endpoint.pk, policy, configured.max_replays_per_event))
    return tuple(result)
