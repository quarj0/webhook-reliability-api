from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from apps.controlplane import go_scheduled_replay_snapshot as snapshot


@pytest.mark.parametrize("plan,environment,active,expected", [
    ("team", "production", True, True),
    ("flex", "production", True, False),
    ("free", "production", True, False),
    ("team", "testing", True, False),
    ("team", "production", False, False),
])
def test_scheduled_projection_is_team_production_and_project_scoped(
    monkeypatch, plan, environment, active, expected,
):
    endpoint = SimpleNamespace(pk="allowed")
    destinations = Mock()
    destinations.filter.return_value.order_by.return_value = [endpoint]
    project = SimpleNamespace(
        is_active=True, environment=environment, account_id="owner",
        account=SimpleNamespace(is_active=active), endpoints=destinations,
    )
    entitlement = Mock(return_value=plan)
    configured = Mock(return_value=SimpleNamespace(
        trigger=snapshot.AUTO_REPLAY_SCHEDULED, max_replays_per_event=10,
    ))
    monkeypatch.setattr(snapshot, "effective_resource_plan", entitlement)
    monkeypatch.setattr(snapshot, "configured_auto_replay", configured)
    policies = {"allowed": b"a" * 32, "foreign": b"f" * 32}
    result = snapshot.scheduled_replay_projection(project, policies)
    if expected:
        assert result == (("allowed", b"a" * 32, 10),)
        entitlement.assert_called_once_with("owner")
        destinations.filter.assert_called_once_with(
            pk__in=policies, is_active=True, transport="http",
        )
        configured.assert_called_once_with(endpoint, "team")
    else:
        assert result == ()
        destinations.filter.assert_not_called()
        configured.assert_not_called()
