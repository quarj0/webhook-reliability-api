"""CLI metrics preserve project scoping and distinguish backlog from completion."""

import json

from typer.testing import CliRunner

from hookstride_cli import console as console_module
from hookstride_cli import main as cli

PROJECT = "11111111-1111-4111-8111-111111111111"
runner = CliRunner()


def snapshot(rate=100):
    return {
        "events": {
            "delivered": 3,
            "failed": 0,
            "pending": 7,
            "recovered_after_retry": 1,
            "terminal_success_rate": rate,
        },
        "queue": {
            "due_pending": 2,
            "scheduled_pending": 5,
            "delivering": 0,
            "oldest_due_wait_seconds": None,
            "expired_leases": 0,
            "blocked_credentials": 0,
        },
    }


def test_metrics_json_is_scoped_read_only_and_preserves_server_values(monkeypatch):
    calls = []

    def request(session, path, **kwargs):
        calls.append((session.environment, path, kwargs))
        return snapshot()

    monkeypatch.setattr(cli, "_request", request)
    result = runner.invoke(
        cli.app, ["--env", "dev", "--project", PROJECT, "--json", "metrics", "--days", "30"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == snapshot()
    assert calls == [
        ("dev", f"/control/v2/projects/{PROJECT}/delivery-metrics/", {"params": {"days": 30}})
    ]


def test_metrics_invalid_window_makes_no_request(monkeypatch):
    monkeypatch.setattr(
        cli, "_request", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("network"))
    )
    result = runner.invoke(cli.app, ["--project", PROJECT, "metrics", "--days", "2"])
    assert result.exit_code != 0
    assert isinstance(result.exception, cli.CLIError)
    assert "1, 7 or 30" in str(result.exception)


def test_metrics_requires_selected_project_before_network(monkeypatch, tmp_path):
    monkeypatch.setenv("HOOKSTRIDE_CONFIG_FILE", str(tmp_path / "missing.json"))
    monkeypatch.setattr(
        cli, "_request", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("network"))
    )
    assert runner.invoke(cli.app, ["metrics"]).exit_code != 0


def test_metrics_empty_completion_is_not_zero_success_and_credential_problem_is_actionable(
    monkeypatch,
):
    data = snapshot(None)
    data["queue"].update(blocked_credentials=2, expired_leases=1)
    monkeypatch.setattr(cli, "_request", lambda *a, **kw: data)
    result = runner.invoke(cli.app, ["--project", PROJECT, "metrics"])
    assert result.exit_code == 0, result.output
    assert "0%" not in result.stdout
    assert "Hookstride Support" in result.stdout
    assert "excludes waiting" in result.stdout
    assert "not service uptime" in result.stdout
    assert "awaiting recovery" in result.stdout


def test_legacy_stats_json_keeps_contract_but_terminal_names_denominator(monkeypatch):
    data = {"events": {"total": 10, "delivered": 3, "failed": 0, "pending": 7, "success_rate": 30}}
    monkeypatch.setattr(cli, "_request", lambda *a, **kw: data)
    args = ["--project", PROJECT]
    assert json.loads(runner.invoke(cli.app, [*args, "--json", "stats"]).stdout) == data
    text = runner.invoke(cli.app, [*args, "stats"]).stdout
    assert "Delivered / all includes pending" in text


def test_metrics_console_alias_and_json_match_one_off_command(monkeypatch):
    monkeypatch.setattr(cli, "_request", lambda *a, **kw: snapshot())
    session = cli.Session("dev", None, PROJECT, False, True)
    shell = console_module.HookstrideConsole(session)
    assert shell.execute_line("show metrics") is True
    assert shell.execute_line("json metrics --days 1") is True
    assert "metrics" in console_module.ROOT_COMMANDS


def test_pipeline_status_requires_healthy_worker_and_keeps_default_json_contract(monkeypatch):
    calls = []

    def request(_session, path, **kw):
        calls.append(path)
        return (
            {"status": "ok"}
            if path == "/health/"
            else {"status": "ready"}
            if path == "/ready/"
            else {"status": "ok", "runtime": "go", "api_version": "v2"}
            if path == "/api/v2/health/"
            else {"status": "degraded"}
        )

    monkeypatch.setattr(cli, "_request", request)
    result = runner.invoke(cli.app, ["--api-version", "v2", "--json", "status", "--pipeline"])
    assert result.exit_code == 1
    assert calls == ["/health/", "/ready/", "/api/v2/health/", "/status/"]
    assert json.loads(result.stdout)["pipeline"]["status"] == "degraded"


def test_json_event_export_preserves_truncation_and_filters_without_mutations(monkeypatch):
    calls = []
    data = {
        "results": [{"id": PROJECT, "payload": {"token": "[REDACTED]"}}],
        "limit": 200,
        "truncated": True,
    }

    def request(_session, path, **kwargs):
        calls.append((path, kwargs))
        return data

    monkeypatch.setattr(cli, "_request", request)
    result = runner.invoke(
        cli.app,
        [
            "--project",
            PROJECT,
            "--json",
            "events",
            "export",
            "--status",
            "failed",
            "--origin",
            "incoming",
            "--type",
            "order.paid",
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == data
    assert "truncated" in result.stderr.lower()
    assert calls == [
        (
            f"/control/v1/projects/{PROJECT}/events/export/",
            {
                "params": {
                    "export_type": "json",
                    "status": "failed",
                    "origin": "incoming",
                    "event_type": "order.paid",
                }
            },
        )
    ]
