from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from apps.billing.tasks import auto_commission_go_fleet
from apps.controlplane.go_project_sync import go_pilot_disabled_reason


def test_auto_commission_runs_with_pinned_target_without_manual_toggle():
    target_id = str(uuid4())
    with override_settings(GO_FLEET_TARGET_ID=target_id), patch(
        "apps.billing.tasks.call_command"
    ) as command:
        assert auto_commission_go_fleet.run() == {"status": "completed"}
    command.assert_called_once_with(
        "commission_go_fleet",
        "--apply",
        "--expected-target-id",
        target_id,
    )


def test_auto_commission_reports_missing_target_as_dependency_blocker():
    with override_settings(GO_FLEET_TARGET_ID=""), patch(
        "apps.billing.tasks.call_command"
    ) as command:
        result = auto_commission_go_fleet.run()
    assert result == {
        "status": "blocked",
        "missing": ["HOOKSTRIDE_GO_FLEET_TARGET_ID"],
    }
    command.assert_not_called()


def test_auto_commission_reports_blocked_workspaces_for_next_beat_retry():
    target_id = str(uuid4())
    with override_settings(GO_FLEET_TARGET_ID=target_id), patch(
        "apps.billing.tasks.call_command",
        side_effect=CommandError("Some workspaces could not safely transfer ownership."),
    ):
        result = auto_commission_go_fleet.run()
    assert result["status"] == "blocked"
    assert "ownership" in result["reason"]


def test_beat_schedules_go_fleet_commission_without_feature_opt_in():
    schedule = settings.CELERY_BEAT_SCHEDULE["auto-commission-go-fleet-workspaces"]
    assert schedule["task"] == "apps.billing.tasks.auto_commission_go_fleet"
    assert schedule["schedule"] == 60.0
    assert schedule["options"]["expires"] == 55


def test_hosted_publisher_reconciles_without_control_worker_owner_credentials():
    root = Path(__file__).resolve().parents[1]
    source = (root / "config/settings.py").read_text()
    assert 'if RUNTIME_ROLE not in {"hosted-control", "hosted-publisher"}:' in source
    refresh = (root / "deploy/go-staging/refresh-project.sh").read_text()
    assert "install_go_fleet_authority --apply" in refresh
    assert "commission_go_fleet --apply" in refresh
    assert "sleep 60" in refresh


def test_fleet_owned_project_is_not_limited_by_single_project_pilot_rules():
    project = SimpleNamespace(pk=uuid4(), django_admission_epoch=7)
    assert go_pilot_disabled_reason(project) is None


def test_commission_command_names_missing_dependencies_without_exposing_values(monkeypatch):
    for name in (
        "HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL",
        "HOOKSTRIDE_GO_FLEET_WORKER_LOGIN",
        "HOOKSTRIDE_GO_FLEET_LEGACY_LOGIN",
        "HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN",
        "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY",
        "HOOKSTRIDE_GO_INBOUND_CONFIG_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(CommandError) as error:
        call_command("commission_go_fleet", "--apply", "--expected-target-id", str(uuid4()))
    message = str(error.value)
    assert "HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL" in message
    assert "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY" in message
    assert "HOOKSTRIDE_GO_INBOUND_CONFIG_KEY" in message
    assert "secret" not in message.lower()
