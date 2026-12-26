"""Isolated CLI tests: no live API tokens, endpoints, or Paystack calls."""

import json
import uuid

import httpx
import pytest
from typer.testing import CliRunner

from hookstride_cli import main as cli

runner = CliRunner()
PROJECT = str(uuid.UUID("11111111-1111-4111-8111-111111111111"))
EVENT = str(uuid.UUID("22222222-2222-4222-8222-222222222222"))


def _authenticated(monkeypatch, tmp_path):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", "whrctl_test_not_real")
    monkeypatch.setenv("HOOKSTRIDE_CONFIG_FILE", str(tmp_path / "hookstride.json"))


def test_root_banner_and_version():
    version = runner.invoke(cli.app, ["--version"])
    assert version.exit_code == 0
    assert version.stdout.strip() == "hookstride 1.3.0"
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
    assert data["environment"] == "production"
    assert data["api_url"] == "https://api.hookstride.com"


def test_reject_insecure_remote_api_origin(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    result = runner.invoke(cli.app, ["--api-url", "http://remote.example", "config", "show"])
    assert result.exit_code != 0


def test_selected_project_is_separate_by_environment(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    monkeypatch.setattr(cli, "_request", lambda _session, _path, **_kw: {"name": "Test"})
    saved = runner.invoke(cli.app, ["projects", "use", PROJECT])
    assert saved.exit_code == 0
    production = runner.invoke(cli.app, ["--json", "config", "show"])
    dev = runner.invoke(cli.app, ["--env", "dev", "--json", "config", "show"])
    assert json.loads(production.stdout)["project"] == PROJECT
    assert json.loads(dev.stdout)["project"] is None
    assert "whrctl" not in (tmp_path / "hookstride.json").read_text()
    assert (tmp_path / "hookstride.json").stat().st_mode & 0o077 == 0
    assert list(tmp_path.glob(".settings-*")) == []


def test_numbered_project_selection_matches_listing_and_saves_uuid(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    second = "44444444-4444-4444-8444-444444444444"
    # Deliberately unsorted: the row numbers must not depend on API order.
    projects = [
        {"id": PROJECT, "name": "Production", "account_name": "Demo"},
        {"id": second, "name": "Local Forwarding QA", "account_name": "Demo"},
    ]
    calls = []

    def fake_request(_session, path, **_kwargs):
        calls.append(path)
        return projects if path.endswith("/projects/") else {"name": "Local Forwarding QA"}

    monkeypatch.setattr(cli, "_request", fake_request)
    listed = runner.invoke(cli.app, ["--env", "dev", "projects", "list"])
    assert listed.exit_code == 0, listed.output
    assert listed.stdout.index("Local Forwarding QA") < listed.stdout.index("Production")
    assert any(line.lstrip().startswith("1  Local Forwarding QA") for line in listed.stdout.splitlines())
    assert any(line.lstrip().startswith("2  Production") for line in listed.stdout.splitlines())

    used = runner.invoke(cli.app, ["--env", "dev", "projects", "use", "1"])
    assert used.exit_code == 0, used.output
    assert second in used.output
    config = json.loads((tmp_path / "hookstride.json").read_text())
    assert config["projects"]["dev"] == second
    assert f"/control/v2/projects/{second}/" in calls

    direct = runner.invoke(cli.app, ["--env", "dev", "projects", "use", PROJECT])
    assert direct.exit_code == 0, direct.output
    assert json.loads((tmp_path / "hookstride.json").read_text())["projects"]["dev"] == PROJECT

    before = (tmp_path / "hookstride.json").read_text()
    for invalid in ["0", "3", "9999999", "-1", "bad"]:
        result = runner.invoke(cli.app, ["--env", "dev", "projects", "use", invalid])
        assert result.exit_code != 0, invalid
        assert (tmp_path / "hookstride.json").read_text() == before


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
    response = cli._request(session, "/control/v2/me/")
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
        cli._request(session, "/control/v2/me/")
    except cli.CLIError as error:
        assert "secret-token-leak" not in str(error)
        assert "Authentication rejected" in str(error)
    else:
        raise AssertionError("Expected authentication failure")



def test_keys_list_only_prints_masked_metadata(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    calls = []

    def fake_request(_session, path, **_kwargs):
        calls.append(path)
        return [{"id": EVENT, "name": "Receiver", "masked_key": "whrk_abcd_…",
                 "is_active": True, "expires_at": "2027-01-01T00:00:00Z"}]

    monkeypatch.setattr(cli, "_request", fake_request)
    result = runner.invoke(cli.app, ["--project", PROJECT, "keys", "list"])
    assert result.exit_code == 0
    assert "whrk_abcd_" in result.stdout
    assert f"/projects/{PROJECT}/api-keys/" in calls[0]


def test_incoming_lookups_are_scoped_to_selected_project(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    requested = []

    def fake_request(_session, path, **_kwargs):
        requested.append(path)
        if path.endswith("/routes/"):
            return {"routes": [{"id": EVENT, "source": "source-1",
                                "endpoint": "destination-1", "event_pattern": "*",
                                "is_active": True}]}
        if path.endswith("/bindings/"):
            return {"bindings": []}
        return {"keys": []}

    monkeypatch.setattr(cli, "_request", fake_request)
    for args in (["incoming", "routes"], ["incoming", "bindings"],
                 ["incoming", "registration-keys"]):
        result = runner.invoke(cli.app, ["--project", PROJECT, "--json", *args])
        assert result.exit_code == 0, result.stdout
        assert PROJECT in requested[-1]
        assert "whrctl_test_not_real" not in result.stdout
    assert requested[0].endswith("/incoming/routes/")
    assert requested[1].endswith("/incoming/bindings/")
    assert requested[2].endswith("/incoming/registration-keys/")


def test_missing_token_fails_without_emitting_credentials(monkeypatch, tmp_path):
    monkeypatch.delenv("HOOKSTRIDE_CONTROL_TOKEN", raising=False)
    monkeypatch.setenv("HOOKSTRIDE_CONFIG_FILE", str(tmp_path / "hookstride.json"))
    result = runner.invoke(cli.app, ["auth", "status"])
    assert result.exit_code != 0
    assert isinstance(result.exception, cli.CLIError)
    assert "Control token missing" in str(result.exception)


def test_invalid_port_rejected_before_auth_header_is_built(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    result = runner.invoke(
        cli.app, ["--api-url", "https://api.example:abc", "auth", "status"]
    )
    assert result.exit_code != 0
    assert "whrctl_test_not_real" not in result.stdout
    assert "Invalid API origin" in result.output


def test_malformed_ipv6_origin_rejected_safely(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    result = runner.invoke(cli.app, ["--api-url", "https://[malformed", "status"])
    assert result.exit_code != 0
    assert "whrctl_test_not_real" not in result.stdout


def test_httpx_invalid_url_exposes_no_authorization_data(monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", "whrctl_dont_log_this_value")

    def invalid_client(**kwargs):
        raise httpx.InvalidURL("malformed URL (contains internal request details)")

    monkeypatch.setattr(cli.httpx, "Client", invalid_client)
    session = cli.Session("dev", None, None, True, True)
    try:
        cli._request(session, "/control/v2/me/")
    except cli.CLIError as error:
        assert "whrctl_dont_log_this_value" not in str(error)
        assert "internal request details" not in str(error)
        assert "Unable to reach" in str(error)
    else:
        raise AssertionError("Expected a sanitized CLI error")



def test_compact_projects_table_has_no_box_and_no_wrapped_uuid(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, _path, **_kw: [{
            "name": "Production", "account_name": "Beta Testing", "role": "owner",
            "subscription": {"plan_code": "free"}, "id": PROJECT,
        }],
    )
    result = runner.invoke(cli.app, ["projects", "list"])
    assert result.exit_code == 0
    assert "Projects\n========" in result.stdout
    assert "Name" in result.stdout
    assert "Workspace" in result.stdout
    assert "----------" in result.stdout
    assert PROJECT in result.stdout
    assert not any(char in result.stdout for char in "┏┓┗┛╭╮╯╰│┃┳┻")


def test_compact_table_uses_available_width_without_wrapping(monkeypatch, tmp_path):
    from io import StringIO
    from types import SimpleNamespace

    from rich.console import Console

    output = StringIO()
    session = cli.Session("dev", None, None, False, True)
    session.console = Console(file=output, width=48, force_terminal=False)
    context = SimpleNamespace(obj=session)
    cli._table(
        context,
        "Projects",
        ["Name", "Workspace", "Role", "Plan", "Project ID"],
        [["Production", "Beta Testing", "owner", "free", PROJECT]],
    )
    lines = output.getvalue().splitlines()
    assert lines[0] == "Projects"
    assert lines[1] == "========"
    assert all(len(line) < 48 for line in lines)
    assert len(lines) == 5
    assert "owner" in lines[-1]


def test_compact_table_preserves_full_values_in_json_mode(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    reference = "whr_26268b64f6dd6ab19faf51bb6df30464"
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, _path, **_kw: {
            "records": [{
                "reference": reference, "plan_code": "flex", "currency": "GHS",
                "amount_minor": 3000, "status": "abandoned",
                "created_at": "2026-11-04T09:54:17Z",
            }]
        },
    )
    result = runner.invoke(cli.app, ["--project", PROJECT, "--json", "billing", "history"])
    assert result.exit_code == 0
    records = json.loads(result.stdout)
    assert records[0]["reference"] == reference
    assert records[0]["status"] == "abandoned"


def test_project_name_rich_markup_is_displayed_literally(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    malicious_name = "[red]Receiver[/red][link=https://example.test]!"
    monkeypatch.setattr(
        cli, "_request", lambda _session, _path, **_kw: {"name": malicious_name}
    )
    result = runner.invoke(cli.app, ["projects", "use", PROJECT])
    assert result.exit_code == 0
    assert malicious_name in result.stdout


def test_event_details_escape_untrusted_rich_markup(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    event_type = "[bold red]booking.failed[/bold red]"
    destination = "[link=https://example.test]Injected[/link]"
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, _path, **_kw: {
            "id": EVENT,
            "event_type": event_type,
            "destination_name": destination,
            "status": "failed",
            "attempts": [],
        },
    )
    result = runner.invoke(cli.app, ["--project", PROJECT, "events", "show", EVENT])
    assert result.exit_code == 0
    assert event_type in result.stdout
    assert destination in result.stdout


def test_auth_status_escapes_untrusted_email_markup(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    fake_email = "user[red]@example.test"
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, _path, **_kw: {
            "user": {"email": fake_email}, "memberships": []
        },
    )
    result = runner.invoke(cli.app, ["auth", "status"])
    assert result.exit_code == 0
    assert fake_email in result.stdout


def test_terminal_output_encodes_osc52_and_csi_in_event_type(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    # OSC 52 clipboard replacement plus CSI clear-screen; neither is safe to emit.
    hostile = "payment.updated" + "\x1b]52;c;SGVsbG8=\x1b\\" + "\x1b[2J"
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, _path, **_kw: {
            "results": [{
                "id": EVENT, "event_type": hostile, "destination_name": "Receiver",
                "status": "failed", "attempt_count": 1,
                "created_at": "2026-11-04T09:54:17Z",
            }]
        },
    )
    result = runner.invoke(cli.app, ["--project", PROJECT, "events", "list"])
    assert result.exit_code == 0
    assert "\x1b" not in result.stdout
    assert "\x1b]52" not in result.stdout
    # Compact columns may truncate the visible "\\x1b" marker.
    assert "payment.updated\\x" in result.stdout
    assert cli._safe_terminal_text(hostile).count("\\x1b") == 3


def test_terminal_sanitizer_neutralizes_c1_bidi_and_line_controls():
    payload = "A\x9d52;c;test\x07B\u202eC\rD\nE\tF\x7f"
    safe = cli._safe_terminal_text(payload)
    assert "\x9d" not in safe
    assert "\u202e" not in safe
    assert not any(char in safe for char in ("\r", "\n", "\t", "\x07", "\x7f"))
    assert "\\x9d" in safe
    assert "\\u202e" in safe
    assert "\\x0d" in safe
    assert "\\x0a" in safe
    assert "\\x09" in safe
    assert "\\x7f" in safe


def test_event_detail_sanitizes_control_characters(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)
    hostile = "Receiver" + "\x1b]52;c;SGVsbG8=\x1b\\"
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, _path, **_kw: {
            "id": EVENT, "event_type": "payment.updated", "status": "failed",
            "destination_name": hostile, "attempts": [],
        },
    )
    result = runner.invoke(cli.app, ["--project", PROJECT, "events", "show", EVENT])
    assert result.exit_code == 0
    assert "\x1b" not in result.stdout
    assert "\\x1b" in result.stdout


def test_json_mode_retains_original_data_but_emits_no_raw_terminal_controls(
    monkeypatch, tmp_path,
):
    _authenticated(monkeypatch, tmp_path)
    hostile = "payment.updated" + "\x1b]52;c;SGVsbG8=\x1b\\" + "\u202e"
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, _path, **_kw: {
            "results": [{"id": EVENT, "event_type": hostile, "status": "failed"}]
        },
    )
    result = runner.invoke(cli.app, ["--project", PROJECT, "--json", "events", "list"])
    assert result.exit_code == 0
    assert "\x1b" not in result.stdout
    assert "\u202e" not in result.stdout
    assert json.loads(result.stdout)["results"][0]["event_type"] == hostile



def test_status_online_shows_one_compact_indicator(monkeypatch):
    called = []

    def fake_request(_session, path, **kwargs):
        called.append((path, kwargs.get("authenticate")))
        return (
            {"status": "ok"} if path == "/health/"
            else {"status": "ok", "runtime": "go", "api_version": "v2"} if path == "/api/v2/health/"
            else {"status": "ready", "checks": {"database": True, "cache": True}}
        )

    monkeypatch.setattr(cli, "_request", fake_request)
    result = runner.invoke(cli.app, ["--api-version", "v2", "status"])
    assert result.exit_code == 0
    assert called == [("/health/", False), ("/ready/", False), ("/api/v2/health/", False)]
    assert "Hookstride" in result.stdout
    assert "● Online" in result.stdout
    assert "Hookstride API" not in result.stdout
    assert "Health endpoint responded" not in result.stdout
    assert "Readiness endpoint responded" not in result.stdout
    assert "api-dev.hookstride" not in result.stdout


def test_status_offline_on_unreachable_api(monkeypatch):
    def fake_request(_session, path, **_kwargs):
        if path == "/health/":
            return {"status": "ok"}
        raise cli.CLIError("Unable to reach the Hookstride API.")

    monkeypatch.setattr(cli, "_request", fake_request)
    result = runner.invoke(cli.app, ["--api-version", "v2", "status"])
    assert result.exit_code == 1
    assert "● Offline" in result.stdout
    assert "Health endpoint responded" not in result.stdout
    assert "Unable to reach" not in result.stdout


def test_status_offline_when_not_ready_despite_healthy(monkeypatch):
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, path, **_kwargs: (
            {"status": "ok"} if path == "/health/"
            else {"status": "ok", "runtime": "go", "api_version": "v2"} if path == "/api/v2/health/"
            else {"status": "not_ready", "checks": {"database": False}}
        ),
    )
    result = runner.invoke(cli.app, ["--api-version", "v2", "status"])
    assert result.exit_code == 1
    assert "● Offline" in result.stdout
    assert "● Online" not in result.stdout


def test_status_offline_when_dependency_check_fails(monkeypatch):
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, path, **_kwargs: (
            {"status": "ok"} if path == "/health/"
            else {"status": "ok", "runtime": "go", "api_version": "v2"} if path == "/api/v2/health/"
            else {"status": "ready", "checks": {"database": True, "cache": False}}
        ),
    )
    result = runner.invoke(cli.app, ["--api-version", "v2", "status"])
    assert result.exit_code == 1
    assert "● Offline" in result.stdout


def test_status_json_preserves_control_checks_and_includes_v2(monkeypatch):
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, path, **_kwargs: (
            {"status": "ok"} if path == "/health/"
            else {"status": "ok", "runtime": "go", "api_version": "v2"} if path == "/api/v2/health/"
            else {"status": "ready", "checks": {"database": True}}
        ),
    )
    result = runner.invoke(cli.app, ["--api-version", "v2", "--json", "status"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "api_v2": {"status": "ok", "runtime": "go", "api_version": "v2"},
        "health": {"status": "ok"},
        "ready": {"status": "ready", "checks": {"database": True}},
    }


def test_status_json_unready_is_nonzero_but_keeps_original_checks(monkeypatch):
    monkeypatch.setattr(
        cli, "_request",
        lambda _session, path, **_kwargs: (
            {"status": "ok"} if path == "/health/"
            else {"status": "ok", "runtime": "go", "api_version": "v2"} if path == "/api/v2/health/"
            else {"status": "not_ready", "checks": {"cache": False}}
        ),
    )
    result = runner.invoke(cli.app, ["--api-version", "v2", "--json", "status"])
    assert result.exit_code == 1
    assert json.loads(result.stdout) == {
        "api_v2": {"status": "ok", "runtime": "go", "api_version": "v2"},
        "health": {"status": "ok"},
        "ready": {"status": "not_ready", "checks": {"cache": False}},
    }


def test_status_json_unreachable_is_nonzero(monkeypatch):
    monkeypatch.setattr(
        cli, "_request",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(cli.CLIError("Disconnected")),
    )
    result = runner.invoke(cli.app, ["--api-version", "v2", "--json", "status"])
    assert result.exit_code != 0
    assert "● Offline" not in result.stdout


def test_proxy_setup_failure_is_reported_without_transport_details(monkeypatch, tmp_path):
    _authenticated(monkeypatch, tmp_path)

    def broken_proxy(**_options):
        raise ImportError("SOCKS proxy fixture with private details")

    monkeypatch.setattr(httpx, "Client", broken_proxy)
    result = runner.invoke(cli.app, ["--api-version", "v2", "--json", "status"])

    assert result.exit_code == 1
    assert isinstance(result.exception, cli.CLIError)
    assert "Unable to reach the Hookstride API." in str(result.exception)
    assert "private details" not in str(result.exception)
    assert result.exception.__suppress_context__
    assert "Traceback" not in result.output


def test_environment_socks_proxy_is_supported(monkeypatch):
    # Construction configures the SOCKS transport without opening a socket.
    monkeypatch.setenv("ALL_PROXY", "socks5://127.0.0.1:1")
    monkeypatch.setenv("all_proxy", "socks5://127.0.0.1:1")
    with httpx.Client():
        pass

@pytest.mark.parametrize("origin,accepted", [
    ("https://api.hookstride.com", True),
    ("https://api.hookstride.com:443", True),
    ("https://api-dev.hookstride.com", True),
    ("https://api.hookstride.com:444", False),
    ("https://api.hookstride.com.evil.invalid", False),
    ("https://custom.example", False),
])
def test_sanitized_health_shape_only_trusted_for_canonical_tls(monkeypatch, origin, accepted):
    def request(_session, path, **_kw):
        return {"/health/": {"status": "ok"}, "/ready/": {"status": "ready"},
                "/api/v2/health/": {"status": "ok", "api_version": "v2"}}[path]
    monkeypatch.setattr(cli, "_request", request)
    result = runner.invoke(cli.app, ["--api-url", origin, "--json", "status"])
    assert result.exit_code == (0 if accepted else 1)
    assert json.loads(result.stdout)["api_v2"] == {"status": "ok", "api_version": "v2"}


@pytest.mark.parametrize("response", [
    {"status": "ok"},
    {"status": "ok", "runtime": "go", "api_version": "v1"},
    {"status": "ok", "runtime": "django", "api_version": "v2"},
    {"status": "not_ready", "runtime": "go", "api_version": "v2"},
])
def test_status_fails_closed_if_v2_identity_is_incorrect(monkeypatch, response):
    def request(_session, path, **_kw):
        return {"/health/": {"status": "ok"}, "/ready/": {"status": "ready"},
                "/api/v2/health/": response}[path]
    monkeypatch.setattr(cli, "_request", request)
    result = runner.invoke(cli.app, ["--api-version", "v2", "--json", "status"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["api_v2"] == response


@pytest.mark.parametrize("path", [
    "/api/v1/events/", "/control/v1/me/", "/api/v2/../v1/events/",
    "/api/v2/%2e%2e/v1/events/", "//evil.example/api/v2/events/",
    "https://evil.example/api/v2/events/", "/api/v2/events/?next=/api/v1/",
    "/control/v2/me/#fragment",
])
def test_v2_transport_refuses_noncanonical_routes_before_network(monkeypatch, path):
    monkeypatch.setattr(cli.httpx, "Client", lambda **_kw: pytest.fail("Unexpected network request"))
    with pytest.raises(cli.CLIError, match="selected version"):
        cli._request(cli.Session("dev", None, PROJECT, False, True), path)


def test_public_v2_probe_never_transmits_credentials(monkeypatch):
    original = httpx.Client
    calls = []

    def handler(request):
        calls.append(request)
        assert "Authorization" not in request.headers
        return httpx.Response(200, json={"status": "ok", "runtime": "go", "api_version": "v2"})

    monkeypatch.setattr(cli.httpx, "Client",
                        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    session = cli.Session("dev", None, PROJECT, False, True)
    for path in cli.PUBLIC_PROBE_PATHS:
        with pytest.raises(cli.CLIError, match="unauthenticated GET"):
            cli._request(session, path, auth_token="whrk_fixture")
    result = cli._request(session, "/api/v2/health/", authenticate=False)
    assert result["api_version"] == "v2"
    assert len(calls) == 1

def test_v2_status_missing_reports_origin_not_project(monkeypatch):
    original = httpx.Client
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path == "/api/v2/health/":
            return httpx.Response(404, json={})
        return httpx.Response(200, json={"status": "ready" if request.url.path == "/ready/" else "ok"})

    monkeypatch.setattr(cli.httpx, "Client",
                        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(cli.CLIError, match="API v2 is unavailable at this origin"):
        cli._request(cli.Session("dev", None, PROJECT, True, True),
                     "/api/v2/health/", authenticate=False)
    assert paths == ["/api/v2/health/"]
