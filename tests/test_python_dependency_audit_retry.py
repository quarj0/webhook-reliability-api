import subprocess
import sys
from pathlib import Path
from textwrap import dedent
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts.ci import retry_python_dependency_audit as audit

CLEAN = '{"dependencies":[{"name":"fixture","version":"1","vulns":[]}]}'


@pytest.mark.parametrize(
    ("outcomes", "expected_code", "expected_report", "delays"),
    [
        ([(2, None), (2, ""), (0, CLEAN)], 0, CLEAN, [5, 10]),
        ([(2, None), (2, None), (3, None)], 3, None, [5, 10]),
        ([(1, '{"dependencies":[{"vulns":[{"id":"fixture"}]}]}')], 1,
         '{"dependencies":[{"vulns":[{"id":"fixture"}]}]}', []),
        ([(1, "malformed")], 1, "malformed", []),
        ([(0, None)], 0, None, []),
    ],
)
def test_retries_only_failure_without_any_report(
    tmp_path, outcomes, expected_code, expected_report, delays,
):
    report = tmp_path / "backend.json"
    report.write_text("stale output must not suppress retries")
    iterator = iter(outcomes)

    def fake_run(command, *, check):
        assert not check
        assert not report.exists()
        assert command[:4] == ("uvx", "--python", "3.14.6", "pip-audit")
        assert command[4:9] == ("--no-deps", "--disable-pip", "--strict", "--format", "json")
        assert command[-4:] == ("-r", str(tmp_path / "backend-requirements.txt"), "-o", str(report))
        code, output = next(iterator)
        if output is not None:
            report.write_text(output)
        return SimpleNamespace(returncode=code)

    sleep = Mock()
    assert audit.run_audit(tmp_path, "backend", run=fake_run, sleep=sleep) == expected_code
    assert [call.args[0] for call in sleep.call_args_list] == delays
    assert (report.read_text() if report.exists() else None) == expected_report
    assert not list(iterator)


def test_cli_report_path_is_separate(tmp_path):
    backend = tmp_path / "backend.json"
    backend.write_text("backend result")
    run = Mock(return_value=SimpleNamespace(returncode=0))
    assert audit.run_audit(tmp_path, "cli", run=run) == 0
    command = run.call_args.args[0]
    assert command[-4:] == (
        "-r", str(tmp_path / "cli-requirements.txt"), "-o", str(tmp_path / "cli.json"),
    )
    assert backend.read_text() == "backend result"


@pytest.mark.parametrize(
    ("backend", "code", "exit_code"),
    [
        (CLEAN, "0", 0),
        (CLEAN, "2", 1),
        (None, "0", 1),
        ("malformed", "0", 1),
        ('{"dependencies":[]}', "0", 1),
        ('{"dependencies":[{"name":"fixture","skip_reason":"unavailable"}]}', "0", 1),
        ('{"dependencies":[{"name":"fixture","vulns":[{"id":"fixture"}]}]}', "0", 1),
    ],
)
def test_workflow_validation_remains_fail_closed(tmp_path, backend, code, exit_code):
    path = Path(__file__).resolve().parents[1] / ".github/workflows/dependency-security-audit.yml"
    validation = dedent(path.read_text().split("<<'PY'\n", 1)[1].split("\n          PY\n", 1)[0])
    (tmp_path / "cli.json").write_text(CLEAN)
    if backend is not None:
        (tmp_path / "backend.json").write_text(backend)
    result = subprocess.run(
        [sys.executable, "-c", validation, str(tmp_path), code, "0"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == exit_code, result.stdout + result.stderr
