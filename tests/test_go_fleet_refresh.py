"""The recurring staging process must not turn an empty scope into authority."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/go-staging/refresh-project.sh"
TARGET = "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def refresh(tmp_path):
    python = tmp_path / "python"
    python.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALLS"\n'
        'for name in HOOKSTRIDE_GO_DELIVERY_PROJECT_ID HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS '
        'HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID HOOKSTRIDE_GO_INBOUND_CONFIG_FILE; do\n'
        '  if printenv "$name" >/dev/null 2>&1; then exit 90; fi\n'
        'done\n'
        'if [ "$2" = commission_go_fleet ] && [ "$3" = --check ]; then\n'
        '  exit "${CHECK_EXIT:-0}"\n'
        'fi\n'
        'if [ "$2" = prepare_go_fleet ]; then exit "${PREPARE_EXIT:-0}"; fi\n'
        'if [ "$2" = sweep_go_credit_holds ]; then exit "${SWEEP_EXIT:-0}"; fi\n'
        'if [ "$2" = sync_go_project ]; then\n'
        '  test -z "${HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN:-}" || exit 1\n'
        '  test -z "${HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS:-}" || exit 1\n'
        '  test -z "${HOOKSTRIDE_GO_DASHBOARD_REPLAY_TOKEN:-}" || exit 1\n'
        'fi\n'
    )
    python.chmod(0o700)
    calls = tmp_path / "calls"

    def run(**settings):
        env = {"PATH": f"{tmp_path}:{os.defpath}", "CALLS": str(calls), **settings}
        result = subprocess.run(
            ["sh", str(SCRIPT), "--once"], env=env, capture_output=True,
            text=True, timeout=5, check=False,
        )
        return result, calls.read_text().splitlines() if calls.exists() else []

    return run


def test_fleet_refresh_discovers_all_projects_without_a_pilot(refresh):
    result, calls = refresh(
        HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET,
    )
    assert result.returncode == 0, result.stderr
    assert calls == [
        f"manage.py commission_go_fleet --check --expected-target-id {TARGET}",
        f"manage.py prepare_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py commission_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py sweep_go_credit_holds --expected-target-id {TARGET}",
    ]


@pytest.mark.parametrize("settings", [
    {"HOOKSTRIDE_GO_FLEET_TARGET_ID": TARGET, "HOOKSTRIDE_GO_DELIVERY_PROJECT_ID": TARGET},
    {"HOOKSTRIDE_GO_FLEET_TARGET_ID": TARGET, "HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS": TARGET},
    {"HOOKSTRIDE_GO_FLEET_TARGET_ID": TARGET, "HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID": TARGET},
    {"HOOKSTRIDE_GO_FLEET_TARGET_ID": TARGET, "HOOKSTRIDE_GO_INBOUND_CONFIG_FILE": "/retired.json"},
])
def test_fleet_refresh_discards_retired_injected_settings(refresh, settings):
    result, calls = refresh(**settings)
    assert result.returncode == 0, result.stderr
    assert calls == [
        f"manage.py commission_go_fleet --check --expected-target-id {TARGET}",
        f"manage.py prepare_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py commission_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py sweep_go_credit_holds --expected-target-id {TARGET}",
    ]


def test_failed_target_preparation_does_not_run_legacy_sync(refresh):
    result, calls = refresh(
        HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET,
        PREPARE_EXIT="1",
    )
    assert result.returncode != 0
    assert calls == [
        f"manage.py commission_go_fleet --check --expected-target-id {TARGET}",
        f"manage.py prepare_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py sweep_go_credit_holds --expected-target-id {TARGET}",
    ]


def test_unbound_installation_does_not_commission_or_discover_all_tenants(refresh):
    result, calls = refresh()
    assert result.returncode == 0, result.stderr
    assert calls == ["manage.py sync_go_project --enable-delivery --allow-idle"]


def test_unbound_refresh_ignores_retired_pilot_environment(refresh):
    result, calls = refresh(HOOKSTRIDE_GO_DELIVERY_PROJECT_ID=TARGET)
    assert result.returncode == 0, result.stderr
    assert calls == ["manage.py sync_go_project --enable-delivery --allow-idle"]


def test_unbound_refresh_does_not_publish_history_credentials(refresh):
    result, calls = refresh(
        HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN="whdr_" + "ab" * 32,
        HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS="{}",
        HOOKSTRIDE_GO_DASHBOARD_REPLAY_TOKEN="whrr_" + "cd" * 32,
    )
    assert result.returncode == 0, result.stderr
    assert calls == ["manage.py sync_go_project --enable-delivery --allow-idle"]


def test_failed_preflight_prevents_preparation_and_commissioning(refresh):
    result, calls = refresh(HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET, CHECK_EXIT="1")
    assert result.returncode != 0
    assert calls == [
        f"manage.py commission_go_fleet --check --expected-target-id {TARGET}",
        f"manage.py sweep_go_credit_holds --expected-target-id {TARGET}",
    ]



def test_hold_sweep_failure_never_makes_funded_runtime_unhealthy(refresh):
    result, calls = refresh(HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET, SWEEP_EXIT="1")
    assert result.returncode == 0, result.stderr
    assert "existing funded delivery is unaffected" in result.stderr
    assert calls == [
        f"manage.py commission_go_fleet --check --expected-target-id {TARGET}",
        f"manage.py prepare_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py commission_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py sweep_go_credit_holds --expected-target-id {TARGET}",
    ]
