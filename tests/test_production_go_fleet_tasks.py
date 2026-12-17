from unittest.mock import patch
from uuid import UUID

import pytest
from django.core.management.base import CommandError

from apps.controlplane.go_fleet_tasks import refresh_production_go_fleet

MODULE = "apps.controlplane.go_fleet_tasks"
TARGET = "11111111-1111-1111-1111-111111111111"


def test_periodic_refresh_never_commissions_or_targets_staging(monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_GO_FLEET_TARGET_ID", TARGET)
    monkeypatch.setenv("HOOKSTRIDE_GO_FLEET_WORKER_LOGIN", "staging")
    with patch(f"{MODULE}.call_command") as command:
        refresh_production_go_fleet.run()
        command.assert_not_called()
        monkeypatch.setenv("HOOKSTRIDE_GO_FLEET_WORKER_LOGIN", "hookstride_prod_go_worker")
        refresh_production_go_fleet.run()
        assert command.call_args.args == ("commission_go_fleet",)
        assert command.call_args.kwargs["production_refresh"] is True
        assert command.call_args.kwargs["expected_target_id"] == UUID(TARGET)
        assert "apply" not in command.call_args.kwargs


def test_periodic_refresh_requires_nonzero_target(monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_GO_FLEET_WORKER_LOGIN", "hookstride_prod_go_worker")
    for value in ("", "invalid", str(UUID(int=0))):
        monkeypatch.setenv("HOOKSTRIDE_GO_FLEET_TARGET_ID", value)
        with patch(f"{MODULE}.call_command") as command:
            with pytest.raises(CommandError, match="pinned fleet"):
                refresh_production_go_fleet.run()
            command.assert_not_called()


def test_periodic_refresh_sanitizes_failures(monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_GO_FLEET_WORKER_LOGIN", "hookstride_prod_go_worker")
    monkeypatch.setenv("HOOKSTRIDE_GO_FLEET_TARGET_ID", TARGET)
    with (
        patch(f"{MODULE}.call_command", side_effect=RuntimeError("private detail")),
        pytest.raises(CommandError, match="^Production fleet configuration refresh failed"),
    ):
        refresh_production_go_fleet.run()
