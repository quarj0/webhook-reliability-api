"""Isolated CLI tests: no live API tokens, endpoints, or Paystack calls."""

import json
import uuid

import httpx
from typer.testing import CliRunner

from hookstride_cli import main as cli

runner = CliRunner()
PROJECT = str(uuid.UUID("11111111-1111-4111-8111-111111111111"))
EVENT = str(uuid.UUID("22222222-2222-4222-8222-222222222222"))


def _authenticated(monkeypatch, tmp_path):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", "whrctl_test_not_real")
    monkeypatch.setenv("HOOKSTRIDE_CONFIG_FILE", str(tmp_path / "hookstride.json"))


def test_root_banner_and_version():
    assert runner.invoke(cli.app, ["--version"]).exit_code == 0
    result = runner.invoke(cli.app, [])
    assert result.exit_code == 0
    assert "HOOKSTRIDE" in result.stdout


def test_config_never_echoes_control_token(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    result = runner.invoke(cli.app, ["--json", "config", "show"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["token_configured"] is True
    assert "whrctl_test_not_real" not in result.stdout
    assert data["environment"] == "dev"


def test_reject_insecure_remote_api_origin(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    result = runner.invoke(cli.app, ["--api-url", "http://remote.example", "config", "show"])
    assert result.exit_code != 0


def test_selected_project_is_separate_by_environment(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    monkeypatch.setattr(cli, "_request", lambda _session, _path, **_kw: {"name": "Test"})
    saved = runner.invoke(cli.app, ["projects", "use", PROJECT])
    assert saved.exit_code == 0
    dev = runner.invoke(cli.app, ["--json", "config", "show"])
    production = runner.invoke(cli.app, ["--env", "production", "--json", "config", "show"])
    assert json.loads(dev.stdout)["project"] == PROJECT
    assert json.loads(production.stdout)["project"] is None
    assert "whrctl" not in (tmp_path / "hookstride.json").read_text()


def test_projects_and_events_json_output(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    paths = []

    def fake_request(_session, path, **kwargs):
        paths.append((path, kwargs.get("params")))
        if path.endswith("/projects/"):
            return [{"id": PROJECT, "name": "Production", "account_name": "Beta Testing",
                     "role": "owner", "subscription": {"plan_code": "free"}}]
        return {"results": [{"id": EVENT, "event_type": "booking.confirmed",
                             "destination_name": "Receiver", "status": "failed",
                             "attempt_count": 3, "created_at": "2026-11-04T10:00:00Z"}],
                "count": 1}

    monkeypatch.setattr(cli, "_request", fake_request)
    projects = runner.invoke(cli.app, ["--json", "projects", "list"])
    assert projects.exit_code == 0
    assert json.loads(projects.stdout)[0]["name"] == "Production"
    events = runner.invoke(
        cli.app, ["--project", PROJECT, "--json", "events", "list", "--status", "failed"]
    )
    assert events.exit_code == 0
    assert json.loads(events.stdout)["results"][0]["status"] == "failed"
    assert paths[-1][1]["status"] == "failed"
    assert f"/projects/{PROJECT}/events/" in paths[-1][0]


def test_billing_history_preserves_abandoned_status(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, _path, **_kw: {
            "records": [{"reference": "whr_example", "plan_code": "flex",
                         "currency": "GHS", "amount_minor": 3000,
                         "status": "abandoned", "created_at": "2026-11-04T09:54:00Z"}],
        },
    )
    result = runner.invoke(cli.app, ["--project", PROJECT, "billing", "history"])
    assert result.exit_code == 0
    assert "ABANDONED" in result.stdout
    assert "GHS 30.00" in result.stdout


def test_client_sends_token_only_in_authorization_header(monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", "whrctl_test_token")
    seen = []
    original_client = httpx.Client

    def handle(request):
        seen.append(request)
        return httpx.Response(200, json={"user": {"email": "test@example.com"}})

    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(cli.httpx, "Client", lambda **kw: original_client(transport=transport, **kw))
    session = cli.Session("dev", None, None, True, True)
    response = cli._request(session, "/control/v1/me/")
    assert response["user"]["email"] == "test@example.com"
    assert len(seen) == 1
    assert seen[0].headers["Authorization"] == "Bearer whrctl_test_token"
    assert "whrctl" not in str(seen[0].url)


def test_http_401_is_generic_and_never_reveals_provider_body(monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", "whrctl_test_token")
    original_client = httpx.Client
    transport = httpx.MockTransport(
        lambda request: httpx.Response(401, json={"detail": "secret-token-leak"})
    )
    monkeypatch.setattr(cli.httpx, "Client", lambda **kw: original_client(transport=transport, **kw))
    session = cli.Session("dev", None, None, True, True)
    try:
        cli._request(session, "/control/v1/me/")
    except cli.CLIError as error:
        assert "secret-token-leak" not in str(error)
        assert "Authentication rejected" in str(error)
    else:
        raise AssertionError("Expected authentication failure")
