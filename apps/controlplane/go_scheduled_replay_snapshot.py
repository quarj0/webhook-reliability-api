"""Dormant trusted snapshot preparation for commissioned scheduled replay.

This helper intentionally has no sync caller. The future caller must publish the
complete snapshot transactionally with destination config and generation update.
"""
import json

from apps.billing.plan_policy import AUTO_REPLAY_ON_RECOVERY, AUTO_REPLAY_SCHEDULED
from apps.billing.workspace_entitlements import effective_resource_plan
from apps.destinations.auto_replay import configured_auto_replay


def scheduled_replay_projection(project, approved_destination_policies, *, versioned_plan=None):
    """Return only the current Team project's explicitly scheduled destinations."""
    if (
        not project.is_active
        or not project.account.is_active
        or project.environment != "production"
    ):
        return ()
    plan = versioned_plan if versioned_plan is not None else effective_resource_plan(
        project.account_id,
    )
    if plan not in {"team", "custom"} or not approved_destination_policies:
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


def publish_scheduled_replay_projection(
    cursor, project, generation, approved_destination_policies, *, versioned_plan=None,
):
    """Publish once, inside the publisher transaction of that exact generation.

    A non-Team account projects no rows, which withdraws previous capability.
    Never call from the worker path or without the verified projector migration.
    """
    if type(generation) is not int or generation < 0:
        raise ValueError("Expected the project's published generation.")
    rows = scheduled_replay_projection(project, approved_destination_policies,
                                       versioned_plan=versioned_plan)
    snapshot = [
        {"destination_id": str(destination), "policy": policy.hex(), "cap": cap}
        for destination, policy, cap in rows
    ]
    cursor.execute(
        "SELECT hookstride_data.publish_scheduled_replay(%s, %s, %s::jsonb)",
        (project.pk, generation, json.dumps(snapshot)),
    )


def publish_lease_replay_projection(
    cursor, project, generation, approved_destination_policies, *, versioned_plan=None,
):
    """Replace only the current Flex/Team recovery policy under publisher authority."""
    if type(generation) is not int or generation < 0:
        raise ValueError("Expected the project's published generation.")
    rows = []
    if project.is_active and project.account.is_active and project.environment == "production":
        plan = versioned_plan if versioned_plan is not None else effective_resource_plan(
            project.account_id,
        )
        if plan in {"flex", "team", "custom"}:
            for endpoint in project.endpoints.filter(
                pk__in=approved_destination_policies, is_active=True, transport="http",
            ).order_by("pk"):
                configured = configured_auto_replay(endpoint, plan)
                if not configured or configured.trigger != AUTO_REPLAY_ON_RECOVERY:
                    continue
                digest = approved_destination_policies[endpoint.pk]
                if not isinstance(digest, bytes) or len(digest) != 32:
                    raise ValueError("Expected a sealed destination policy digest.")
                rows.append({
                    "destination_id": str(endpoint.pk),
                    "policy": digest.hex(),
                    "plan": plan,
                    "cap": configured.max_replays_per_event,
                })
    cursor.execute(
        "SELECT hookstride_data.publish_recovery_replay(%s, %s, %s::jsonb)",
        (project.pk, generation, json.dumps(rows)),
    )

