"""Write commands use scoped Control API requests; no live credentials required."""

import json
import uuid

import httpx
from typer.testing import CliRunner

from hookstride_cli import main as cli

runner = CliRunner()
PROJECT = str(uuid.UUID("11111111-1111-4111-8111-111111111111"))
WORKSPACE = str(uuid.UUID("22222222-2222-4222-8222-222222222222"))
DESTINATION = str(uuid.UUID("33333333-3333-4333-8333-333333333333"))
TOKEN = "whrctl_fake_unit_test"


def setup_env(monkeypatch, tmp_path):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", TOKEN)
    monkeypatch.setenv("HOOKSTRIDE_CONFIG_FILE", str(tmp_path / "config.json"))


def mock_api(monkeypatch, handler):
    original = httpx.Client
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(cli.httpx, "Client", lambda **kw: original(transport=transport, **kw))


def test_project_create_and_update_use_scoped_methods(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    calls = []

    def handler(request):
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(201, json={
                "id": PROJECT, "name": "Orders", "account_id": WORKSPACE, "slug": "orders"
            })
        return httpx.Response(200, json={"id": PROJECT, "name": "Orders API"})

    mock_api(monkeypatch, handler)
    created = runner.invoke(cli.app, [
        "--env", "dev", "--json", "projects", "create", "--account", WORKSPACE,
        "--name", "Orders", "--slug", "orders", "--use",
    ])
    assert created.exit_code == 0, created.output
    assert json.loads(created.stdout)["id"] == PROJECT
    saved = json.loads((tmp_path / "config.json").read_text())
    assert saved["projects"]["dev"] == PROJECT
    assert TOKEN not in (tmp_path / "config.json").read_text()
    assert calls[0].method == "POST"
    assert calls[0].url.path == "/control/v1/projects/"
    assert calls[0].headers["Authorization"] == "Bearer " + TOKEN
    assert json.loads(calls[0].content) == {
        "account_id": WORKSPACE, "name": "Orders", "slug": "orders"
    }

    updated = runner.invoke(cli.app, [
        "--env", "dev", "--json", "projects", "update", PROJECT, "--name", "Orders API",
    ])
    assert updated.exit_code == 0, updated.output
    assert calls[1].method == "PATCH"
    assert calls[1].url.path == f"/control/v1/projects/{PROJECT}/"
    assert json.loads(calls[1].content) == {"name": "Orders API"}


def test_destination_create_masks_one_time_secret_unless_requested(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    calls = []
    SECRET = "whsec_sensitive_example"

    def handler(request):
        calls.append(request)
        return httpx.Response(201, json={
            "destination": {
                "id": DESTINATION, "name": "Receiver",
                "url": "https://example.com/hook", "is_active": True,
            },
            "signing_secret": SECRET,
        })

    mock_api(monkeypatch, handler)
    arguments = [
        "--project", PROJECT, "--json", "destinations", "create",
        "--name", "Receiver", "--url", "https://example.com/hook",
    ]
    masked = runner.invoke(cli.app, arguments)
    assert masked.exit_code == 0, masked.output
    assert "signing_secret" not in json.loads(masked.stdout)
    assert SECRET not in masked.output
    assert calls[0].method == "POST"
    assert calls[0].url.path == f"/control/v1/projects/{PROJECT}/destinations/"
    assert json.loads(calls[0].content) == {
        "name": "Receiver", "url": "https://example.com/hook"
    }

    revealed = runner.invoke(cli.app, [*arguments, "--show-secret"])
    assert revealed.exit_code == 0, revealed.output
    assert json.loads(revealed.stdout)["signing_secret"] == SECRET


def test_destination_update_is_project_scoped_and_only_sends_requested_fields(
    monkeypatch, tmp_path,
):
    setup_env(monkeypatch, tmp_path)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={
            "id": DESTINATION, "name": "Receiver", "is_active": False,
        })

    mock_api(monkeypatch, handler)
    response = runner.invoke(cli.app, [
        "--project", PROJECT, "--json", "destinations", "update", DESTINATION,
        "--name", "Receiver", "--pause",
    ])
    assert response.exit_code == 0, response.output
    assert calls[0].method == "PATCH"
    assert calls[0].url.path == (
        f"/control/v1/projects/{PROJECT}/destinations/{DESTINATION}/"
    )
    assert json.loads(calls[0].content) == {"name": "Receiver", "is_active": False}


def test_validation_failure_never_sends_mutations(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    mock_api(monkeypatch, handler)
    for args in (
        ["--project", PROJECT, "destinations", "update", DESTINATION],
        ["--project", PROJECT, "destinations", "update", DESTINATION, "--pause", "--activate"],
        ["--project", PROJECT, "destinations", "create", "--name", "Test", "--url", "http://unsafe.example"],
        ["projects", "create", "--account", "not-a-uuid", "--name", "Test"],
    ):
        result = runner.invoke(cli.app, args)
        assert result.exit_code != 0
    assert not calls


def test_write_errors_do_not_echo_sensitive_server_details(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    secret = "whrctl_should_never_be_echoed"
    mock_api(monkeypatch, lambda _: httpx.Response(
        403, json={"detail": f"Token {secret} is invalid"},
    ))
    result = runner.invoke(cli.app, [
        "--project", PROJECT, "destinations", "update", DESTINATION, "--pause",
    ])
    assert result.exit_code != 0
    assert secret not in result.output
    assert "HTTP 403" in str(result.exception)


def test_interactive_console_rejects_any_unlisted_mutations():
    from hookstride_cli import console
    assert console._allowed_cli(["projects", "create", "--name", "Orders"])
    assert console._allowed_cli(["projects", "update", PROJECT, "--name", "New"])
    assert console._allowed_cli(["destinations", "create", "--name", "Target"])
    assert console._allowed_cli(["destinations", "update", DESTINATION, "--pause"])
    assert not console._allowed_cli(["keys", "create", "--name", "danger"])
    assert not console._allowed_cli(["billing", "checkout"])
    assert not console._history_safe("projects create --name Orders --account " + WORKSPACE)
