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
        'if [ "$2" = install_go_fleet_authority ]; then exit "${INSTALL_EXIT:-0}"; fi\n'
        'if [ "$2" = prepare_go_fleet ]; then exit "${PREPARE_EXIT:-0}"; fi\n'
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
        f"manage.py install_go_fleet_authority --apply --expected-target-id {TARGET}",
        f"manage.py prepare_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py commission_go_fleet --apply --expected-target-id {TARGET}",
    ]


@pytest.mark.parametrize("settings", [
    {"HOOKSTRIDE_GO_FLEET_TARGET_ID": TARGET, "HOOKSTRIDE_GO_DELIVERY_PROJECT_ID": TARGET},
    {"HOOKSTRIDE_GO_FLEET_TARGET_ID": TARGET, "HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS": TARGET},
    {"HOOKSTRIDE_GO_FLEET_TARGET_ID": TARGET, "HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID": TARGET},
])
def test_fleet_refresh_fails_closed_without_valid_scope(refresh, settings):
    result, calls = refresh(**settings)
    assert result.returncode != 0
    assert not calls


def test_failed_target_preparation_does_not_run_legacy_sync(refresh):
    result, calls = refresh(
        HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET,
        PREPARE_EXIT="1",
    )
    assert result.returncode != 0
    assert calls == [
        f"manage.py install_go_fleet_authority --apply --expected-target-id {TARGET}",
        f"manage.py prepare_go_fleet --apply --expected-target-id {TARGET}",
    ]


def test_unbound_installation_does_not_commission_or_discover_all_tenants(refresh):
    result, calls = refresh()
    assert result.returncode == 0, result.stderr
    assert calls == ["manage.py sync_go_project --enable-delivery --allow-idle"]


def test_failed_install_never_prepares_or_commissions(refresh):
    result, calls = refresh(HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET, INSTALL_EXIT="1")
    assert result.returncode != 0
    assert calls == [f"manage.py install_go_fleet_authority --apply --expected-target-id {TARGET}"]


@pytest.mark.parametrize("settings", [
    {},
    {"HOOKSTRIDE_GO_DELIVERY_PROJECT_ID": TARGET},
    {"HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS": TARGET},
    {"HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID": TARGET},
])
def test_hosted_publisher_never_runs_unbound_legacy_sync(refresh, settings):
    result, calls = refresh(HOOKSTRIDE_RUNTIME_ROLE="hosted-publisher", **settings)
    assert result.returncode != 0
    assert "requires a pinned Go fleet database" in result.stderr
    assert not calls


def test_hosted_publisher_commissions_without_customer_selector(refresh):
    result, calls = refresh(
        HOOKSTRIDE_RUNTIME_ROLE="hosted-publisher",
        HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET,
    )
    assert result.returncode == 0, result.stderr
    assert calls == [
        f"manage.py install_go_fleet_authority --apply --expected-target-id {TARGET}",
        f"manage.py prepare_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py commission_go_fleet --apply --expected-target-id {TARGET}",
    ]
