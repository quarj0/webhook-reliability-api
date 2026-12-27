"""Offline interactive console tests: no GitHub, provider, or real token access."""

from __future__ import annotations

import json
import os
import warnings
from io import StringIO

import pytest
from rich.console import Console

from hookstride_cli import console as shell_module
from hookstride_cli import main as cli

PROJECT = "ddc21845-d0f1-49af-8d35-2719dc641f69"
EVENT = "22222222-2222-4222-8222-222222222222"
DEV_TOKEN = "whrctl_dev_in_memory_123456789"
PROD_TOKEN = "whrctl_prod_in_memory_987654321"


@pytest.fixture
def shell(monkeypatch, tmp_path):
    monkeypatch.setenv("HOOKSTRIDE_CONFIG_FILE", str(tmp_path / "config.json"))
    monkeypatch.delenv("HOOKSTRIDE_CONTROL_TOKEN", raising=False)
    monkeypatch.delenv("HOOKSTRIDE_DEV_CONTROL_TOKEN", raising=False)
    monkeypatch.delenv("HOOKSTRIDE_PRODUCTION_CONTROL_TOKEN", raising=False)
    output = StringIO()
    session = cli.Session("dev", None, None, False, True)
    session.console = Console(file=output, width=96, force_terminal=False)
    console = shell_module.HookstrideConsole(session)
    console.test_output = output
    return console


def test_console_banner_matches_installed_package_version(shell, monkeypatch):
    from hookstride_cli import __version__

    class FakePromptSession:
        def __init__(self, **_kwargs):
            pass

        def prompt(self, _prompt):
            raise EOFError

    monkeypatch.setattr(shell_module, "PromptSession", FakePromptSession)
    shell.run()
    output = shell.test_output.getvalue()
    assert f"HOOKSTRIDE CONSOLE v{__version__}" in output
    assert __version__ == cli.VERSION
    assert "CONSOLE v0.2\n" not in output


def test_help_is_plain_and_console_returns_to_prompt(shell):
    assert shell.execute_line("help")
    rendered = shell.test_output.getvalue()
    assert "HOOKSTRIDE CONSOLE" not in rendered
    assert "read-only" not in rendered
    assert "set env production" in rendered
    assert "No shell commands" not in rendered
    assert shell.execute_line("exit") is False


def test_command_completion_includes_allowed_management_commands(shell):
    values = set(shell_module.COMMAND_COMPLETIONS)
    assert "auth login" in values
    assert "show projects" in values
    assert "events list --status " in values
    assert "events replay" not in values
    assert "billing pay" not in values
    assert "projects create --name " in values
    assert "destinations update " in values


def test_numbered_use_in_console_stores_resolved_uuid(shell, monkeypatch):
    first = "11111111-1111-4111-8111-111111111111"
    calls = []
    shell.tokens["dev"] = DEV_TOKEN

    def fake_request(_session, path, **_kwargs):
        calls.append(path)
        if path.endswith("/projects/"):
            return [{"id": PROJECT, "name": "Production"},
                    {"id": first, "name": "Local Forwarding QA"}]
        return {"name": "Local Forwarding QA"}

    monkeypatch.setattr(cli, "_request", fake_request)
    assert shell.execute_line("show projects")
    assert shell.execute_line("use 1")
    assert shell.project == first
    assert shell.session.project == first
    assert shell_module._saved_project("dev") == first
    assert shell.execute_line("projects use " + PROJECT)
    assert shell.project == PROJECT
    assert shell.execute_line("use 0")
    assert shell.project == PROJECT
    assert "Project number must be" in shell.test_output.getvalue()
    assert shell_module._history_safe("use 1")
    assert shell_module._history_safe("projects use 2")
    assert not shell_module._history_safe("use whrctl_secret")


def test_history_rejects_secrets_and_arbitrary_input(shell):
    lines = [
        "show projects",
        "help",
        "use " + PROJECT,
        "whrctl_secret_do_not_save",
        "events list --search very-private-query",
        "curl --header Authorization:Bearer something",
        "auth login",
        "set env dev",
    ]
    for line in lines:
        shell.history.append_string(line)
    history = list(shell.history.get_strings())
    assert "show projects" in history
    assert "use " + PROJECT in history
    assert "auth login" in history
    assert "set env dev" in history
    assert not any("secret" in line or "private" in line for line in history)
    assert len(history) == 5


def test_history_is_never_persisted(shell, tmp_path):
    shell.history.append_string("show projects")
    assert not (tmp_path / "config.json").exists()


def test_unknown_shell_and_mutating_commands_never_reach_api(shell, monkeypatch):
    called = []

    def fake_api(*args, **kwargs):
        called.append(args)
        return {}

    monkeypatch.setattr(cli, "_request", fake_api)
    for line in (
        "!curl https://example.test",
        "rm -rf /",
        "events replay " + EVENT,
        "billing buy flex",
        "keys rotate " + PROJECT,
        "auth login extra",
        "show unauthorized",
        "json events replay " + EVENT,
    ):
        assert shell.execute_line(line)
    assert not called
    assert "Unknown" in shell.test_output.getvalue()
    assert "curl https" not in shell.test_output.getvalue()



def test_console_allows_only_project_destination_write_commands(shell, monkeypatch, capsys):
    shell.tokens["dev"] = DEV_TOKEN
    shell.project = PROJECT
    shell.session.project = PROJECT
    seen = []

    def fake_request(session, path, **kwargs):
        seen.append((session.environment, path, kwargs,
                     os.environ.get("HOOKSTRIDE_CONTROL_TOKEN")))
        if path.endswith("/destinations/"):
            return {
                "destination": {"id": EVENT, "name": "Receiver", "url": "https://example.com/hooks"},
                "signing_secret": "test_only_one_time_secret",
            }
        return {"id": PROJECT, "name": "Updated", "role": "owner"}

    monkeypatch.setattr(cli, "_request", fake_request)
    assert shell.execute_line('projects update ' + PROJECT + ' --name "Updated"')
    assert shell.execute_line('destinations create --name Receiver --url https://example.com/hooks')
    assert shell.execute_line('destinations update ' + EVENT + ' --pause')
    assert len(seen) == 3
    assert all(env == "dev" and token == DEV_TOKEN for env, _path, _args, token in seen)
    assert seen[0][2]["method"] == "PATCH"
    assert seen[1][2]["method"] == "POST"
    assert seen[2][2]["json_body"] == {"is_active": False}
    shell.history.append_string('destinations create --name Receiver --url https://example.com/hooks')
    assert not list(shell.history.get_strings())
    assert "test_only_one_time_secret" in capsys.readouterr().out
    assert DEV_TOKEN not in shell.test_output.getvalue()
    assert not os.path.exists(os.environ["HOOKSTRIDE_CONFIG_FILE"])
    assert shell.execute_line('billing pay flex')
    assert len(seen) == 3


def test_console_refuses_writes_without_environment_token(shell, monkeypatch):
    shell.project = PROJECT
    shell.session.project = PROJECT
    requests = []
    monkeypatch.setattr(cli, "_request", lambda *args, **kw: requests.append(args))
    assert shell.execute_line('destinations update ' + EVENT + ' --resume')
    assert not requests
    assert "No management token" in shell.test_output.getvalue()


def test_dev_token_cannot_cross_into_production(shell, monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", DEV_TOKEN)
    assert shell._current_token() == DEV_TOKEN
    assert shell.execute_line("set env production")
    assert shell.environment == "production"
    assert shell._current_token() is None
    assert shell.session.origin == cli.ORIGINS["production"]

    def request(*_args, **_kwargs):
        raise AssertionError("Should not send any request without token")

    monkeypatch.setattr(cli, "_request", request)
    assert shell.execute_line("auth status")
    assert "No management token" in shell.test_output.getvalue()

    assert shell.execute_line("set env dev")
    assert shell._current_token() == DEV_TOKEN
    assert shell.session.origin == cli.ORIGINS["dev"]


def test_env_specific_token_used_only_for_matching_target(shell, monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", DEV_TOKEN)
    monkeypatch.setenv("HOOKSTRIDE_PRODUCTION_CONTROL_TOKEN", PROD_TOKEN)
    recorded = []

    def request(session, path, **_kwargs):
        recorded.append((session.origin, path, os.getenv("HOOKSTRIDE_CONTROL_TOKEN")))
        return {"user": {"email": "user@example.test"}, "memberships": []}

    monkeypatch.setattr(cli, "_request", request)
    assert shell.execute_line("auth status")
    assert recorded[-1][2] == DEV_TOKEN
    assert shell.execute_line("set env production")
    assert shell.execute_line("auth status")
    assert recorded[-1][2] == PROD_TOKEN
    assert recorded[-1][0] == cli.ORIGINS["production"]
    assert os.getenv("HOOKSTRIDE_CONTROL_TOKEN") == DEV_TOKEN


def test_auth_login_prompts_hidden_and_is_scoped(shell, monkeypatch):
    monkeypatch.setattr(shell_module.getpass, "getpass", lambda _prompt: DEV_TOKEN)
    calls = []

    def request(session, path, **_kwargs):
        calls.append((session.origin, path, os.getenv("HOOKSTRIDE_CONTROL_TOKEN")))
        return {"user": {"email": "user@example.test"}}

    monkeypatch.setattr(cli, "_request", request)
    assert shell.execute_line("auth login --with-token")
    assert calls == [(cli.ORIGINS["dev"], "/control/v2/me/", DEV_TOKEN)]
    assert shell._current_token() == DEV_TOKEN
    assert DEV_TOKEN not in shell.test_output.getvalue()
    assert not os.getenv("HOOKSTRIDE_CONTROL_TOKEN")
    assert shell.execute_line("auth logout")
    assert shell._current_token() is None
    assert "Signed out" in shell.test_output.getvalue()


def test_failed_authentication_never_caches_token(shell, monkeypatch):
    monkeypatch.setattr(shell_module.getpass, "getpass", lambda _prompt: DEV_TOKEN)
    def reject(*_args, **_kwargs):
        raise cli.CLIError("Authentication rejected")
    monkeypatch.setattr(cli, "_request", reject)
    assert shell.execute_line("auth login --with-token")
    assert shell._current_token() is None
    assert DEV_TOKEN not in shell.test_output.getvalue()
    assert "Token verification failed" in shell.test_output.getvalue()


def test_login_never_echoes_token_on_invalid_input(shell, monkeypatch):
    value = "whrctl_too short"
    monkeypatch.setattr(shell_module.getpass, "getpass", lambda _prompt: value)
    assert shell.execute_line("auth login --with-token")
    assert value not in shell.test_output.getvalue()
    assert shell._current_token() is None


def test_use_persists_project_and_back_clears_interactive_context(shell, monkeypatch, tmp_path):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", DEV_TOKEN)
    requests = []

    def request(session, path, **_kwargs):
        requests.append(path)
        return {"id": PROJECT, "name": "Production"}

    monkeypatch.setattr(cli, "_request", request)
    assert shell.execute_line("use " + PROJECT)
    assert shell.project == PROJECT
    assert requests[-1].endswith(f"/projects/{PROJECT}/")
    saved = json.loads((tmp_path / "config.json").read_text())
    assert saved["projects"]["dev"] == PROJECT
    assert DEV_TOKEN not in (tmp_path / "config.json").read_text()

    assert shell.execute_line("back")
    assert shell.project is None
    previous = len(requests)
    assert shell.execute_line("show events")
    assert len(requests) == previous
    assert "No project selected" in shell.test_output.getvalue()


def test_read_only_alias_dispatch_uses_existing_api(shell, monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", DEV_TOKEN)
    shell.project = PROJECT
    shell.session.project = PROJECT
    calls = []

    def request(session, path, **kwargs):
        calls.append((path, kwargs, os.getenv("HOOKSTRIDE_CONTROL_TOKEN")))
        return {"records": [{"reference": "whr_example", "status": "abandoned",
                             "amount_minor": 3000, "currency": "GHS", "plan_code": "flex"}]}

    monkeypatch.setattr(cli, "_request", request)
    assert shell.execute_line("show payments")
    assert calls[-1][0].endswith(f"/projects/{PROJECT}/billing/")
    assert calls[-1][2] == DEV_TOKEN
    assert os.getenv("HOOKSTRIDE_CONTROL_TOKEN") == DEV_TOKEN


def test_json_alias_preserves_full_opaque_values(shell, monkeypatch, capsys):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", DEV_TOKEN)
    tokenless_reference = "whr_" + "0" * 60
    def request(_session, _path, **_kwargs):
        return [{"id": PROJECT, "name": "Test", "account_name": "Workspace",
                 "role": "owner", "subscription": {"plan_code": "free"},
                 "reference": tokenless_reference}]

    monkeypatch.setattr(cli, "_request", request)
    assert shell.execute_line("json projects list")
    result = capsys.readouterr().out
    assert json.loads(result)[0]["reference"] == tokenless_reference


def test_two_environments_keep_distinct_project_selection(shell, monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", DEV_TOKEN)
    monkeypatch.setenv("HOOKSTRIDE_PRODUCTION_CONTROL_TOKEN", PROD_TOKEN)
    other = "33333333-3333-4333-8333-333333333333"
    monkeypatch.setattr(cli, "_request", lambda *_args, **_kwargs: {"name": "Project"})
    assert shell.execute_line("use " + PROJECT)
    assert shell.execute_line("set env production")
    assert shell.project is None
    assert shell.execute_line("use " + other)
    assert shell.project == other
    assert shell.execute_line("set env dev")
    assert shell.project == PROJECT


def test_console_is_rejected_when_not_interactive(shell, monkeypatch):
    monkeypatch.setattr(shell_module.os, "isatty", lambda fd: False)
    with pytest.raises(cli.CLIError, match="requires a terminal"):
        shell_module.run_console(shell.session)


def test_raw_token_never_saved_with_project_config(shell, monkeypatch, tmp_path):
    monkeypatch.setattr(shell_module.getpass, "getpass", lambda _prompt: DEV_TOKEN)
    monkeypatch.setattr(cli, "_request", lambda *_args, **_kwargs: {"name": "Project"})
    assert shell.execute_line("auth login --with-token")
    assert shell.execute_line("use " + PROJECT)
    config = (tmp_path / "config.json").read_text()
    assert DEV_TOKEN not in config
    assert "projects" in config


def test_invalid_shlex_quotation_is_sanitized(shell):
    assert shell.execute_line('projects list "broken')
    assert "Invalid command syntax" in shell.test_output.getvalue()
    assert "broken" not in shell.test_output.getvalue()


def test_json_console_not_accepted(shell):
    session = cli.Session("dev", None, None, True, True)
    with pytest.raises(cli.CLIError, match="does not support --json"):
        shell_module.run_console(session)



def test_cancelled_secret_prompt_is_safe(shell, monkeypatch):
    def cancel(_message):
        raise KeyboardInterrupt
    monkeypatch.setattr(shell_module.getpass, "getpass", cancel)
    assert shell.execute_line("auth login --with-token")
    assert "Authentication cancelled" in shell.test_output.getvalue()
    assert "Traceback" not in shell.test_output.getvalue()
    assert shell._current_token() is None


def test_interactive_loop_handles_interrupt_then_exits(shell, monkeypatch):
    commands = iter([KeyboardInterrupt(), "help", "show options", "exit"])

    class FakePromptSession:
        def __init__(self, **kwargs):
            assert kwargs["history"] is shell.history
            assert kwargs["completer"] is shell.completer

        def prompt(self, prompt):
            command = next(commands)
            if isinstance(command, BaseException):
                raise command
            return command

    monkeypatch.setattr(shell_module, "PromptSession", FakePromptSession)
    shell.run()
    out = shell.test_output.getvalue()
    assert "Interrupted" in out
    assert out.count("HOOKSTRIDE CONSOLE") == 1
    assert "● read-only" not in out
    assert "Session options" in out
    assert "Console closed" in out


def test_interactive_loop_clears_volatile_tokens_on_eof(shell, monkeypatch):
    shell.tokens["dev"] = DEV_TOKEN

    class FakePromptSession:
        def __init__(self, **kwargs):
            pass

        def prompt(self, prompt):
            raise EOFError

    monkeypatch.setattr(shell_module, "PromptSession", FakePromptSession)
    shell.run()
    assert shell.tokens == {}
    assert "Console closed" in shell.test_output.getvalue()


def test_invalid_project_token_cannot_be_echoed(shell, monkeypatch):
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", DEV_TOKEN)
    assert shell.execute_line("use " + DEV_TOKEN)
    assert DEV_TOKEN not in shell.test_output.getvalue()
    assert "Expected a valid UUID" in shell.test_output.getvalue()



def test_auth_login_refuses_getpass_visible_fallback(shell, monkeypatch):
    def insecure_prompt(_prompt):
        warnings.warn(
            "Can not control echo on the terminal.",
            shell_module.getpass.GetPassWarning,
            stacklevel=1,
        )
        # Reaching this return would mean visible token input was permitted.
        return DEV_TOKEN

    monkeypatch.setattr(shell_module.getpass, "getpass", insecure_prompt)
    assert shell.execute_line("auth login --with-token")
    output = shell.test_output.getvalue()
    assert "Cannot hide token input" in output
    assert DEV_TOKEN not in output
    assert shell._current_token() is None
    assert shell.tokens == {}



def test_console_status_offline_returns_to_prompt_without_duplicate_error(
    shell, monkeypatch, capsys,
):
    def fake_request(_session, path, **_kwargs):
        if path == "/health/":
            return {"status": "ok"}
        raise cli.CLIError("Unable to connect")

    monkeypatch.setattr(cli, "_request", fake_request)
    assert shell.execute_line("status")
    # The invoked CLI renders through its own Rich stdout, not the shell's
    # synthetic session Console.
    text = capsys.readouterr().out
    assert "● Offline" in text
    assert "Invalid command arguments" not in shell.test_output.getvalue()
    assert "Unable to connect" not in shell.test_output.getvalue()
    assert shell.execute_line("help")


def test_events_show_missing_id_keeps_console_authenticated(shell, monkeypatch):
    shell.project = PROJECT
    shell.session.project = PROJECT
    shell.tokens["dev"] = DEV_TOKEN
    monkeypatch.setattr(
        cli, "_request", lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("Missing event ID must not call the API")
        ),
    )
    assert shell.execute_line("events show") is True
    assert shell._current_token() == DEV_TOKEN
    assert shell.project == PROJECT
    assert "Usage: events show EVENT_UUID." in shell.test_output.getvalue()
    assert "Console closed" not in shell.test_output.getvalue()


def test_nested_command_systemexit_does_not_destroy_console_session(shell, monkeypatch):
    shell.project = PROJECT
    shell.session.project = PROJECT
    shell.tokens["dev"] = DEV_TOKEN

    def usage_exit(*_args, **_kwargs):
        raise SystemExit(2)

    monkeypatch.setattr(shell.click_command, "main", usage_exit)
    assert shell.execute_line("events list") is True
    assert shell._current_token() == DEV_TOKEN
    assert shell.project == PROJECT
    assert "Invalid command arguments" in shell.test_output.getvalue()
    assert "Console closed" not in shell.test_output.getvalue()


def test_interactive_console_continues_after_missing_event_id(shell, monkeypatch):
    shell.project = PROJECT
    shell.session.project = PROJECT
    shell.tokens["dev"] = DEV_TOKEN
    commands = iter(["events show", "auth status", "exit"])
    seen = []

    class FakePromptSession:
        def __init__(self, **_kwargs):
            pass

        def prompt(self, _prompt):
            return next(commands)

    def request(_session, path, **_kwargs):
        seen.append((path, shell._current_token()))
        return {"user": {"email": "developer@example.test"}}

    monkeypatch.setattr(shell_module, "PromptSession", FakePromptSession)
    monkeypatch.setattr(cli, "_request", request)
    shell.run()
    output = shell.test_output.getvalue()
    assert "Usage: events show EVENT_UUID." in output
    assert seen == [("/control/v2/me/", DEV_TOKEN)]
    assert output.count("Console closed") == 1
    assert shell.tokens == {}


def test_events_send_missing_destination_stays_in_console(shell, monkeypatch):
    shell.project = PROJECT
    shell.session.project = PROJECT
    shell.tokens["dev"] = DEV_TOKEN
    monkeypatch.setattr(
        cli, "_request", lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("Missing destination must never call the API")
        ),
    )
    for command in (
        "events send",
        "events send --wait",
        "events send --type webhook.test",
        "events send --payload-file demo.json --timeout 10 --wait",
        "json events send",
    ):
        assert shell.execute_line(command) is True
    output = shell.test_output.getvalue()
    assert output.count("Usage: events send DESTINATION_UUID [--wait].") == 5
    assert "Console closed" not in output
    assert shell._current_token() == DEV_TOKEN
    assert shell.project == PROJECT
    assert shell.execute_line("help") is True


def test_interactive_console_continues_after_missing_destination_id(shell, monkeypatch):
    shell.project = PROJECT
    shell.session.project = PROJECT
    shell.tokens["dev"] = DEV_TOKEN
    commands = iter(["events send", "events send --wait", "auth status", "exit"])
    seen = []

    class FakePromptSession:
        def __init__(self, **_kwargs):
            pass

        def prompt(self, _prompt):
            return next(commands)

    def request(_session, path, **_kwargs):
        seen.append((path, shell._current_token()))
        return {"user": {"email": "developer@example.test"}}

    monkeypatch.setattr(shell_module, "PromptSession", FakePromptSession)
    monkeypatch.setattr(cli, "_request", request)
    shell.run()
    output = shell.test_output.getvalue()
    assert output.count("Usage: events send DESTINATION_UUID [--wait].") == 2
    assert seen == [("/control/v2/me/", DEV_TOKEN)]
    assert output.count("Console closed") == 1
    assert shell.tokens == {}


def test_events_send_with_destination_still_reaches_cli(shell, monkeypatch):
    shell.project = PROJECT
    shell.session.project = PROJECT
    monkeypatch.setenv("HOOKSTRIDE_DEV_API_KEY", "whrk_test_project_api_key_not_real")
    calls = []
    destination = "091cca81-c714-41da-bf7c-29a56f370c2f"

    def request(_session, path, **kwargs):
        calls.append((path, kwargs))
        return {"id": "d2f4e231-4996-4ae9-aba3-a6dbea6fe950", "status": "pending"}

    monkeypatch.setattr(cli, "_request", request)
    assert shell.execute_line("events send " + destination) is True
    assert calls and calls[0][0] == "/api/v2/events/"
    assert calls[0][1]["json_body"]["endpoint"] == destination
    assert "Console closed" not in shell.test_output.getvalue()


def test_console_metrics_options_and_pipeline_status(shell, monkeypatch):
    shell.tokens["dev"] = DEV_TOKEN
    shell.project = PROJECT
    shell.session.project = PROJECT
    seen = []

    def fake_request(_session, path, **kwargs):
        seen.append((path, kwargs))
        if path == "/health/":
            return {"status": "ok"}
        if path == "/ready/":
            return {"status": "ready"}
        if path == "/api/v2/health/":
            return {"status": "ok", "runtime": "go", "api_version": "v2"}
        if path == "/status/":
            return {"status": "operational"}
        return {"events": {}, "queue": {}}

    monkeypatch.setattr(cli, "_request", fake_request)
    assert shell.execute_line("metrics --days 7")
    assert seen[0][0].endswith("/delivery-metrics/")
    assert seen[0][1]["params"] == {"days": 7}
    assert shell.execute_line("status --pipeline")
    assert any(path == "/status/" for path, _ in seen)
    assert "Unknown or unavailable command" not in shell.test_output.getvalue()


def test_console_metrics_requires_selected_project(shell, monkeypatch):
    shell.tokens["dev"] = DEV_TOKEN
    seen = []
    monkeypatch.setattr(cli, "_request", lambda *args, **kwargs: seen.append(args))
    assert shell.execute_line("metrics --days 7")
    assert not seen
    assert "No project selected" in shell.test_output.getvalue()


def test_console_switching_preserves_selected_version_and_never_guesses(shell, monkeypatch):
    seen = []
    monkeypatch.setattr(shell.click_command, "main", lambda **kwargs: seen.append(kwargs["args"]))
    assert shell.session.api_version == "v2"
    shell.execute_line("status")
    shell.execute_line("set env production")
    assert shell.session.api_version == "v2"
    shell.execute_line("status")
    shell.execute_line("set env dev")
    shell.execute_line("status")
    assert [args[args.index("--api-version") + 1] for args in seen] == ["v2", "v2", "v2"]
    special = shell_module.HookstrideConsole(cli.Session("production", None, None, False, True, "v1"))
    # Explicit migration override remains bound to the initial environment.
    special._set_environment("dev")
    special._set_environment("production")
    assert special.session.api_version == "v1"



def test_console_default_login_opens_browser_flow_not_hidden_token(shell, monkeypatch):
    called = []
    monkeypatch.setattr(cli, "_browser_login", lambda session, **kw: called.append((session.environment, kw)))
    assert shell.execute_line("auth login")
    assert shell.execute_line("auth login --no-browser")
    assert called == [("dev", {"no_browser": False}), ("dev", {"no_browser": True})]
