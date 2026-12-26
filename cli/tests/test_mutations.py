"""Offline tests for the project and destination write commands."""
from __future__ import annotations

import json
import uuid

import httpx
from typer.testing import CliRunner

from hookstride_cli import main as cli

runner = CliRunner()
PROJECT = str(uuid.UUID("11111111-1111-4111-8111-111111111111"))
DESTINATION = str(uuid.UUID("22222222-2222-4222-8222-222222222222"))
ACCOUNT = str(uuid.UUID("33333333-3333-4333-8333-333333333333"))


def auth(monkeypatch, tmp_path):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", "whrctl_test_not_real")
    monkeypatch.setenv("HOOKSTRIDE_CONFIG_FILE", str(tmp_path / "settings.json"))


def test_projects_create_uses_account_scoped_post_and_never_saves_token(monkeypatch, tmp_path):
    auth(monkeypatch, tmp_path)
    calls = []

    def request(session, path, **options):
        calls.append((session.environment, path, options))
        return {"id": PROJECT, "name": "Staging", "slug": "staging", "account_name": "Demo"}

    monkeypatch.setattr(cli, "_request", request)
    result = runner.invoke(cli.app, [
        "--env", "dev", "projects", "create",
        "--account", ACCOUNT, "--name", "  Staging  ", "--slug", "staging",
    ])
    assert result.exit_code == 0, result.output
    assert calls == [("dev", "/control/v2/projects/", {
        "method": "POST", "json_body": {
            "account_id": ACCOUNT, "name": "Staging", "slug": "staging",
        },
    })]
    assert PROJECT in result.stdout
    assert "whrctl_test_not_real" not in result.output
    assert not (tmp_path / "settings.json").exists()


def test_project_update_only_changes_requested_fields(monkeypatch, tmp_path):
    auth(monkeypatch, tmp_path)
    calls = []

    def request(_session, path, **kwargs):
        calls.append((path, kwargs))
        return {"id": PROJECT, "name": "Operations", "slug": "production"}

    monkeypatch.setattr(cli, "_request", request)
    result = runner.invoke(cli.app, [
        "--json", "projects", "update", PROJECT, "--name", "Operations",
    ])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["name"] == "Operations"
    assert calls == [(f"/control/v2/projects/{PROJECT}/", {
        "method": "PATCH", "json_body": {"name": "Operations"},
    })]


def test_missing_update_fields_and_invalid_identifiers_do_not_call_api(monkeypatch, tmp_path):
    auth(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(cli, "_request", lambda *a, **kw: calls.append((a, kw)))
    for command in (
        ["projects", "update", PROJECT],
        ["destinations", "update", DESTINATION],
        ["destinations", "update", DESTINATION, "--pause", "--resume"],
        ["projects", "create", "--name", "Demo", "--account", "bad-account"],
        ["projects", "update", "bad-project", "--name", "New"],
        ["destinations", "update", "bad-destination", "--resume"],
        ["destinations", "create", "--name", "Unsafe", "--url", "http://internal.local"],
        ["destinations", "create", "--name", "Unsafe", "--url", "https://user:pass@example.com/hook"],
        ["destinations", "create", "--name", "Unsafe", "--url", "https://example.com/hook#secret"],
    ):
        result = runner.invoke(cli.app, ["--project", PROJECT, *command])
        assert result.exit_code != 0, (command, result.output)
    assert not calls


def test_destination_create_returns_one_time_secret_without_saving_it(monkeypatch, tmp_path):
    auth(monkeypatch, tmp_path)
    calls = []
    secret = "test_example_signing_secret"

    def request(session, path, **kwargs):
        calls.append((session.environment, path, kwargs))
        return {
            "destination": {"id": DESTINATION, "name": "Receiver", "url": "https://example.com/hooks", "is_active": True},
            "signing_secret": secret,
        }

    monkeypatch.setattr(cli, "_request", request)
    result = runner.invoke(cli.app, [
        "--project", PROJECT, "destinations", "create",
        "--name", "Receiver", "--url", "https://example.com/hooks",
    ])
    assert result.exit_code == 0, result.output
    assert secret in result.stdout
    assert "save this now" in result.stdout
    assert calls == [("production", f"/control/v2/projects/{PROJECT}/destinations/", {
        "method": "POST",
        "json_body": {"name": "Receiver", "url": "https://example.com/hooks"},
    })]
    assert not (tmp_path / "settings.json").exists()


def test_destination_create_json_contains_one_time_secret(monkeypatch, tmp_path):
    auth(monkeypatch, tmp_path)
    monkeypatch.setattr(cli, "_request", lambda *a, **kw: {
        "destination": {"id": DESTINATION, "name": "Receiver"},
        "signing_secret": "test_secret",
    })
    result = runner.invoke(cli.app, [
        "--project", PROJECT, "--json", "destinations", "create",
        "--name", "Receiver", "--url", "https://example.com/hooks",
    ])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["signing_secret"] == "test_secret"


def test_destination_updates_are_scoped_and_support_pause_resume(monkeypatch, tmp_path):
    auth(monkeypatch, tmp_path)
    calls = []

    def request(session, path, **kwargs):
        calls.append((session.environment, path, kwargs))
        return {"id": DESTINATION, "name": "Receiver", "is_active": kwargs["json_body"].get("is_active", True)}

    monkeypatch.setattr(cli, "_request", request)
    for flag, value in [("--pause", False), ("--resume", True)]:
        result = runner.invoke(cli.app, [
            "--env", "dev", "--project", PROJECT,
            "destinations", "update", DESTINATION, flag,
        ])
        assert result.exit_code == 0, result.output
        assert calls[-1] == ("dev", f"/control/v2/projects/{PROJECT}/destinations/{DESTINATION}/", {
            "method": "PATCH", "json_body": {"is_active": value},
        })


def test_post_and_patch_send_token_in_header_only_and_do_not_follow_redirects(monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", "whrctl_test_not_real")
    original = httpx.Client
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201 if request.method == "POST" else 200, json={"id": PROJECT})

    monkeypatch.setattr(cli.httpx, "Client",
                        lambda **opts: original(transport=httpx.MockTransport(handler), **opts))
    session = cli.Session("production", None, None, True, True, "v1")
    for method in ("POST", "PATCH"):
        assert cli._request(
            session, "/control/v1/projects/", method=method, json_body={"name": "Test"}
        )["id"] == PROJECT
    assert [request.method for request in seen] == ["POST", "PATCH"]
    for request in seen:
        assert request.headers["Authorization"] == "Bearer whrctl_test_not_real"
        assert "whrctl_" not in str(request.url)
        assert json.loads(request.content)["name"] == "Test"


def test_forbidden_write_responses_never_expose_backend_body(monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", "whrctl_test_not_real")
    original = httpx.Client
    monkeypatch.setattr(cli.httpx, "Client", lambda **opts: original(
        transport=httpx.MockTransport(lambda _req: httpx.Response(
            403, json={"detail": "test_secret_do_not_echo"}
        )), **opts
    ))
    session = cli.Session("production", None, None, True, True, "v1")
    try:
        cli._request(session, f"/control/v1/projects/{PROJECT}/",
                     method="PATCH", json_body={"name": "New"})
    except cli.CLIError as exc:
        assert "HTTP 403" in str(exc)
        assert "test_secret_do_not_echo" not in str(exc)
    else:
        raise AssertionError("Expected access denial")
