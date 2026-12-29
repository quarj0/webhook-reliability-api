"""The recurring staging process must not turn an empty scope into authority."""

import os
import subprocess
import time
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
        'if [ "$2" = refresh_go_fleet ]; then\n'
        '  if [ "${FAIL_SECOND_CHECK:-0}" = 1 ] && '
        '[ "$(grep -c "refresh_go_fleet --apply" "$CALLS")" -gt 1 ]; then exit 1; fi\n'
        '  [ "${CHECK_EXIT:-0}" = 0 ] || exit 1\n'
        '  if [ "${IGNORE_CORE_TERM:-0}" = 1 ]; then trap "" TERM; fi\n'
        '  echo running >> "$CORE_RUNNING"\n'
        '  /bin/sleep "${PREPARE_DELAY:-0}"\n'
        '  [ "${PREPARE_EXIT:-0}" = 0 ] || exit 1\n'
        '  exit "${APPLY_EXIT:-0}"; fi\n'
        'if [ "$2" = sweep_go_credit_holds ]; then\n'
        '  if [ -f "$MARKER" ]; then echo ready; else echo absent; fi >> "$SWEEP_MARKERS"\n'
        '  if [ "$(grep -c "sweep_go_credit_holds" "$CALLS")" = 1 ]; then\n'
        '    /bin/sleep "${SWEEP_DELAY:-0}"\n'
        '  fi\n'
        '  echo finished >> "$SWEEP_FINISHED"\n'
        '  exit "${SWEEP_EXIT:-0}"\n'
        'fi\n'
        'if [ "$2" = sync_go_project ]; then\n'
        '  test -z "${HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN:-}" || exit 1\n'
        '  test -z "${HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS:-}" || exit 1\n'
        'fi\n'
    )
    python.chmod(0o700)
    # Exercise the actual recurring entrypoint, without changing the real /tmp
    # marker or sleeping 60 seconds. A fake toolchain checks the exact marker
    # pathname and exposes its state from inside the independent sweep.
    touch = tmp_path / "touch"
    touch.write_text(
        '#!/bin/sh\ntest "$#" = 1 && test "$1" = /tmp/hookstride-go-project-synced || exit 91\n'
        'test "${TOUCH_EXIT:-0}" = 0 || exit 1\n'
        ': > "$MARKER"\n'
    )
    rm = tmp_path / "rm"
    rm.write_text(
        '#!/bin/sh\ntest "$#" = 2 && test "$1" = -f && '
        'test "$2" = /tmp/hookstride-go-project-synced || exit 92\n'
        '/bin/rm -f "$MARKER"\n'
    )
    sleep = tmp_path / "sleep"
    sleep.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$1" >> "$SLEEP_DELAYS"\n'
        'if [ "${FAIL_SECOND_CHECK:-0}" = 1 ] && [ "${STOP_FIRST_SLEEP:-0}" = 0 ] && '
        '[ ! -f "$FIRST_SLEEP" ]; then\n'
        '  : > "$FIRST_SLEEP"; exit 0\n'
        'fi\nexit 1\n'
    )
    for tool in (touch, rm, sleep):
        tool.chmod(0o700)
    calls = tmp_path / "calls"
    marker = tmp_path / "marker"
    sweep_markers = tmp_path / "sweep-markers"

    def run(*, recurring=False, timing=False, shutdown=False, **settings):
        env = {
            "PATH": f"{tmp_path}:{os.defpath}", "CALLS": str(calls),
            "MARKER": str(marker), "SWEEP_MARKERS": str(sweep_markers),
            "FIRST_SLEEP": str(tmp_path / "first-sleep"),
            "SLEEP_DELAYS": str(tmp_path / "sleep-delays"),
            "SWEEP_FINISHED": str(tmp_path / "sweep-finished"),
            "CORE_RUNNING": str(tmp_path / "core-running"), **settings,
        }
        if shutdown:
            with subprocess.Popen(
                ["sh", str(SCRIPT)], env=env, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ) as process:
                try:
                    deadline = time.monotonic() + 5
                    observed = tmp_path / "core-running" if shutdown == "core" else sweep_markers
                    needle = "running" if shutdown == "core" else "ready"
                    while not observed.exists() or needle not in observed.read_text():
                        assert process.poll() is None and time.monotonic() < deadline
                        time.sleep(0.02)
                    stopping = time.monotonic()
                    process.terminate()
                    _, stderr = process.communicate(timeout=5)
                    assert process.returncode == 0, stderr
                    if settings.get("IGNORE_CORE_TERM") == "1":
                        assert 1.5 <= time.monotonic() - stopping < 5
                    assert not marker.exists()
                    assert not (tmp_path / "sweep-finished").exists()
                finally:
                    if process.poll() is None:
                        process.kill()
            return
        result = subprocess.run(
            ["sh", str(SCRIPT), *([] if recurring else ["--once"])], env=env, capture_output=True,
            text=True, timeout=80 if timing else 5, check=False,
        )
        if timing:
            return (
                result, sweep_markers.read_text().splitlines(), marker.exists(),
                (tmp_path / "sleep-delays").read_text().splitlines(),
                (tmp_path / "sweep-finished").read_text().splitlines(),
            )
        if recurring:
            return result, sweep_markers.read_text().splitlines(), marker.exists()
        return result, calls.read_text().splitlines() if calls.exists() else []

    return run


def test_fleet_refresh_discovers_all_projects_without_a_pilot(refresh):
    result, calls = refresh(
        HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET,
    )
    assert result.returncode == 0, result.stderr
    assert calls == [
        f"manage.py refresh_go_fleet --apply --expected-target-id {TARGET}",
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
        f"manage.py refresh_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py sweep_go_credit_holds --expected-target-id {TARGET}",
    ]


def test_failed_target_preparation_does_not_run_legacy_sync(refresh):
    result, calls = refresh(
        HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET,
        PREPARE_EXIT="1",
    )
    assert result.returncode != 0
    assert calls == [
        f"manage.py refresh_go_fleet --apply --expected-target-id {TARGET}",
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
    )
    assert result.returncode == 0, result.stderr
    assert calls == ["manage.py sync_go_project --enable-delivery --allow-idle"]


def test_failed_preflight_prevents_preparation_and_commissioning(refresh):
    result, calls = refresh(HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET, CHECK_EXIT="1")
    assert result.returncode != 0
    assert calls == [
        f"manage.py refresh_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py sweep_go_credit_holds --expected-target-id {TARGET}",
    ]



def test_hold_sweep_failure_never_makes_funded_runtime_unhealthy(refresh):
    result, calls = refresh(HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET, SWEEP_EXIT="1")
    assert result.returncode == 0, result.stderr
    assert "existing funded delivery is unaffected" in result.stderr
    assert "Sweep exit=1 budget=0s" in result.stderr
    assert calls == [
        f"manage.py refresh_go_fleet --apply --expected-target-id {TARGET}",
        f"manage.py sweep_go_credit_holds --expected-target-id {TARGET}",
    ]



@pytest.mark.parametrize("settings", [
    {},
    {"SWEEP_EXIT": "1"},
])
def test_recurring_core_readiness_is_visible_before_sweep(refresh, settings):
    _, markers, ready = refresh(
        recurring=True, HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET, **settings,
    )
    assert markers == ["ready"]
    assert ready


@pytest.mark.parametrize("failure", ["CHECK_EXIT", "PREPARE_EXIT", "APPLY_EXIT", "TOUCH_EXIT"])
def test_recurring_failed_core_never_exposes_marker_during_sweep(refresh, failure):
    _, markers, ready = refresh(
        recurring=True, HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET, **{failure: "1"},
    )
    assert markers == ["absent"]
    assert not ready


def test_recurring_failed_core_removes_prior_success_marker_before_sweep(refresh):
    _, markers, ready = refresh(
        recurring=True, HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET, FAIL_SECOND_CHECK="1",
    )
    assert markers == ["ready", "absent"]
    assert not ready


def test_sweep_can_finish_after_slow_django_startup(refresh):
    result, markers, ready, delays, completed = refresh(
        recurring=True, timing=True, HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET,
        SWEEP_DELAY="14",
    )
    assert markers == ["ready"] and ready
    assert completed == ["finished"], result.stderr
    assert len(delays) == 1 and 0 < int(delays[0]) <= 46
    assert "Credit hold admission unavailable" not in result.stderr


def test_slow_commission_and_hung_sweep_do_not_add_sixty_seconds_or_overlap(refresh):
    result, markers, ready, delays, completed_sweeps = refresh(
        recurring=True, timing=True, HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET,
        PREPARE_DELAY="2", SWEEP_DELAY="40", FAIL_SECOND_CHECK="1",
    )
    # The first real sweep is killed after at most thirty seconds. The next core
    # check actually runs serially, fails, and removes the preceding marker.
    assert markers == ["ready", "absent"], result.stderr
    assert completed_sweeps == ["finished"]
    assert not ready
    assert len(delays) == 2
    assert 0 < int(delays[0]) <= 28
    assert 0 < int(delays[1]) <= 60
    assert "Credit hold admission unavailable" in result.stderr
    assert "Sweep exit=124 budget=30s" in result.stderr


def test_core_past_refresh_deadline_skips_sweep_and_retries_without_sleep(refresh):
    result, markers, ready, delays, completed_sweeps = refresh(
        recurring=True, timing=True, HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET,
        PREPARE_DELAY="62", FAIL_SECOND_CHECK="1", STOP_FIRST_SLEEP="1",
    )
    # The first cycle genuinely exceeds 60 seconds. Its sweep is deferred;
    # the second preflight occurs before any sleep and fails closed.
    assert markers == ["absent"], result.stderr
    assert completed_sweeps == ["finished"]
    assert len(delays) == 1
    assert not ready
    assert "Credit hold sweep deferred" in result.stderr
    assert "Go core refresh deadline exceeded" in result.stderr


def test_shutdown_removes_readiness_and_reaps_running_hold_sweep(refresh):
    # The fake management process really sleeps; both it and its child
    # inherit the captured pipe. communicate(timeout=5) proves that the
    # bounded timeout process group does not survive TERM to the entrypoint.
    refresh(
        recurring=True, shutdown=True, HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET,
        SWEEP_DELAY="20",
    )


def test_shutdown_during_core_leaves_no_ready_marker_or_child(refresh):
    refresh(
        recurring=True, shutdown="core", HOOKSTRIDE_GO_FLEET_TARGET_ID=TARGET,
        PREPARE_DELAY="20", IGNORE_CORE_TERM="1",
    )


def test_sync_image_files_support_django_startup(tmp_path):
    """Run the URL checks that precede every sync command outside the checkout."""
    import shutil
    import sys

    root = SCRIPT.parents[2]
    dockerfile = SCRIPT.with_name("Dockerfile.sync")
    for line in dockerfile.read_text().splitlines():
        if not line.startswith("COPY --chown=10001:10001 "):
            continue
        _, _, source, destination = line.split()
        if (root / source).is_dir():
            shutil.copytree(
                root / source, tmp_path / destination, ignore=shutil.ignore_patterns("__pycache__")
            )
        else:
            (tmp_path / destination).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / source, tmp_path / destination)

    subprocess.run(
        [sys.executable, "manage.py", "check"],
        cwd=tmp_path,
        env={"DJANGO_DEBUG": "1", "PATH": os.environ["PATH"]},
        check=True,
        timeout=45,
    )


def test_config_sync_startup_grace_retains_real_readiness_and_steady_checks():
    import yaml

    root = SCRIPT.parents[2]
    for name in ("docker-compose.go-staging.yml", "docker-compose.go-staging.registry.yml"):
        services = yaml.safe_load((root / name).read_text())["services"]
        sync = services["config-sync"]
        assert sync["healthcheck"] == {
            "test": [
                "CMD", "python", "-c",
                (
                    "import os, time; p = '/tmp/hookstride-go-project-synced'; "
                    "raise SystemExit(not os.path.isfile(p) or "
                    "time.time() - os.path.getmtime(p) > 120)"
                ),
            ],
            "interval": "5s", "timeout": "3s", "retries": 6, "start_period": "150s",
        }
        assert sync["depends_on"]["init-schema"]["condition"] == "service_completed_successfully"
        assert services["go-worker"]["depends_on"]["config-sync"]["condition"] == "service_healthy"


@pytest.mark.parametrize("fail_at", [0, 1, 2, None])
def test_single_startup_preserves_phase_order_and_stops_on_failure(fail_at):
    from contextlib import nullcontext
    from unittest.mock import patch

    from django.core.management import call_command
    from django.core.management.base import CommandError

    calls = []

    def phase(**options):
        mode = "apply" if options["apply"] else "check"
        command = "prepare" if "batch_size" in options else "commission"
        calls.append((command, mode, str(options["expected_target_id"])))
        if len(calls) - 1 == fail_at:
            raise CommandError("phase failed")

    expected = [
        ("commission", "check", TARGET),
        ("prepare", "apply", TARGET),
        ("commission", "apply", TARGET),
    ]
    module = "apps.controlplane.management.commands"
    outcome = pytest.raises(CommandError) if fail_at is not None else nullcontext()
    with (
        patch(f"{module}.commission_go_fleet.Command.handle", side_effect=phase),
        patch(f"{module}.prepare_go_fleet.Command.handle", side_effect=phase),
        outcome,
    ):
        call_command("refresh_go_fleet", "--apply", "--expected-target-id", TARGET)
    assert calls == expected[:None if fail_at is None else fail_at + 1]
