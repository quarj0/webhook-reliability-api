"""Interactive Hookstride console with allowlisted project and destination writes.

The console never executes shell commands, retains tokens only in memory,
and stores no command history on disk.
"""

from __future__ import annotations

import contextlib
import getpass
import os
import shlex
import uuid
import warnings
from collections.abc import Iterator

import click
from prompt_toolkit import PromptSession
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.history import InMemoryHistory
from typer.main import get_command

from . import main as cli

# Only these typed commands may execute through the console.
# Write actions are intentionally allowlisted, never automatically unlocked.
ALLOWED_COMMANDS: dict[str, set[str]] = {
    "auth": {"status"},
    "actions": {"list", "context", "workspaces", "preview", "apply"},
    "projects": {"list", "use", "create", "update"},
    "destinations": {"list", "create", "update"},
    "keys": {"list"},
    "events": {"list", "show", "send", "export"},
    "billing": {"status", "history"},
    "incoming": {"sources", "routes", "bindings", "registration-keys"},
    "config": {"show"},
}
ROOT_COMMANDS = {"status", "stats", "metrics", "listen"}

# Aliases that feel like a familiar operator console.
SHOW_TARGETS: dict[str, tuple[str, ...] | None] = {
    "options": None,
    "projects": ("projects", "list"),
    "destinations": ("destinations", "list"),
    "keys": ("keys", "list"),
    "events": ("events", "list"),
    "billing": ("billing", "status"),
    "payments": ("billing", "history"),
    "sources": ("incoming", "sources"),
    "routes": ("incoming", "routes"),
    "bindings": ("incoming", "bindings"),
    "registration-keys": ("incoming", "registration-keys"),
    "stats": ("stats",),
    "metrics": ("metrics",),
    "status": ("status",),
}

SAFE_HISTORY_COMMANDS = frozenset(
    [
        "help", "?", "clear", "exit", "quit", "back", "status", "stats", "metrics",
        "history", "auth login", "auth login --with-token", "auth login --no-browser", "auth logout", "auth status",
        "projects list", "destinations list", "keys list", "billing status",
        "billing history", "events list", "incoming sources",
        "incoming routes", "incoming bindings", "incoming registration-keys",
        "config show", "actions list", "actions context", "actions workspaces",
        *(f"show {name}" for name in SHOW_TARGETS),
        "set env dev", "set env production",
    ]
)
COMMAND_COMPLETIONS = sorted(
    {
        *SAFE_HISTORY_COMMANDS,
        "actions preview ", "actions apply ", "metrics --days ", "listen ", "use ", "projects use ", "events show ", "events send ", "events list --status ",
        "events list --origin ", "events list --page ", "set project ",
        "projects create --name ", "projects update ",
        "destinations create --name ", "destinations update ",
        "set env ", "json ", "show ", "auth ",
    }
)


def _project_uuid(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError):
        raise cli.CLIError("Expected a valid project UUID.") from None


def _is_project_uuid(value: str) -> bool:
    try:
        _project_uuid(value)
        return True
    except cli.CLIError:
        return False


def _saved_project(environment: str) -> str | None:
    settings = cli._read_config().get("projects", {})
    value = settings.get(environment) if isinstance(settings, dict) else None
    if not value:
        return None
    # An old/corrupt settings file should not crash the console.
    try:
        return _project_uuid(value)
    except cli.CLIError:
        return None


def _history_safe(line: str) -> bool:
    """Only retain recognized non-sensitive commands in process memory."""
    if len(line) > 180 or any(ord(ch) < 32 or ord(ch) > 126 for ch in line):
        return False
    line = line.strip()
    if line in SAFE_HISTORY_COMMANDS:
        return True
    tokens = line.split()
    if len(tokens) == 2 and tokens[0] == "use":
        return (tokens[1].isascii() and tokens[1].isdecimal()
                and len(tokens[1]) <= 6) or _is_project_uuid(tokens[1])
    if len(tokens) == 3 and tokens[:2] in (
        ["projects", "use"], ["set", "project"], ["events", "show"],
    ):
        return ((tokens[:2] != ["events", "show"]
                 and tokens[2].isascii() and tokens[2].isdecimal()
                 and len(tokens[2]) <= 6)
                or _is_project_uuid(tokens[2]))
    return False


class SafeMemoryHistory(InMemoryHistory):
    """Only safe, non-sensitive recognized commands enter arrow-key history."""

    def append_string(self, string: str) -> None:
        if _history_safe(string):
            super().append_string(string)



def _missing_send_destination(args: list[str]) -> bool:
    """Check the required send argument before Typer can exit the console."""
    # We deliberately inspect only known options. Unknown options remain
    # Click's responsibility, without interpreting their values as a key.
    index = 2
    valued = {"--type", "--payload-file", "--timeout", "--idempotency-key"}
    while index < len(args):
        token = args[index]
        if token in {"--help", "-h"}:
            return False
        if token in valued:
            index += 2
            continue
        if token in {"--wait", "--no-wait"} or token.startswith("--"):
            index += 1
            continue
        return False  # A positional destination argument was supplied.
    return True


class HookstrideConsole:
    def __init__(self, session: cli.Session) -> None:
        self.session = session
        self.start_environment = session.environment
        self.origins = dict(cli.ORIGINS)
        self.versions = dict(cli.DEFAULT_API_VERSIONS)
        self.versions[session.environment] = session.api_version
        self.origins[session.environment] = session.origin
        self.project = session.project or _saved_project(session.environment)
        self.session.project = self.project
        self.tokens: dict[str, str] = {}  # volatile; never persisted or printed
        self.logged_out: set[str] = set()
        self.history = SafeMemoryHistory()
        self.click_command = get_command(cli.app)
        self.completer = WordCompleter(
            COMMAND_COMPLETIONS, ignore_case=True, sentence=True,
        )

    @property
    def environment(self) -> str:
        return self.session.environment

    def _current_token(self) -> str | None:
        env = self.environment
        if env in self.logged_out:
            return None
        if token := self.tokens.get(env):
            return token
        if token := os.getenv(f"HOOKSTRIDE_{env.upper()}_CONTROL_TOKEN"):
            return token if token.startswith("whrctl_") else None
        # The legacy generic token is bound ONLY to the initial environment.
        # Do not forward a development token to production on "set env".
        if env == self.start_environment:
            token = os.getenv("HOOKSTRIDE_CONTROL_TOKEN", "")
            if token:
                return token if token.startswith("whrctl_") else None
        from .device_auth import DeviceAuthError, load_credential
        try:
            saved = load_credential(self.session)
        except DeviceAuthError as exc:
            raise cli.CLIError(str(exc)) from None
        return saved.token if saved and saved.usable else None

    @contextlib.contextmanager
    def _token_scope(self) -> Iterator[None]:
        """Temporarily expose just the selected environment's token to the CLI."""
        previous = os.environ.get("HOOKSTRIDE_CONTROL_TOKEN")
        current = self._current_token()
        if current:
            os.environ["HOOKSTRIDE_CONTROL_TOKEN"] = current
        else:
            os.environ.pop("HOOKSTRIDE_CONTROL_TOKEN", None)
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop("HOOKSTRIDE_CONTROL_TOKEN", None)
            else:
                os.environ["HOOKSTRIDE_CONTROL_TOKEN"] = previous

    def _write(self, message: str) -> None:
        # Message is trusted markup. Never interpolate raw API fields.
        self.session.console.print(message)

    def _error(self, message: str) -> None:
        self._write(f"[red]✗[/red] {cli._escaped(message)}")

    def _show_help(self) -> None:
        self._write(
            "\n"
            "[bold]help[/bold]                  Show console help\n"
            "[bold]show options[/bold]          Display environment, project and authentication\n"
            "[bold]show projects[/bold]         List accessible projects\n"
            "[bold]projects create --name N --account UUID[/bold]   Create a project\n"
            "[bold]projects update UUID --name N[/bold]     Rename a project\n"
            "[bold]use 1[/bold]                 Select by number from 'show projects'\n"
            "[bold]use UUID[/bold]              Or select by full project ID\n"
            "[bold]back[/bold]                  Leave the active project context\n"
            "[bold]set env dev[/bold]           Switch to development API\n"
            "[bold]set env production[/bold]    Switch to production API\n"
            "[bold]auth login[/bold]            Sign in securely in your browser\n"
            "[bold]auth logout[/bold]           Revoke your saved browser CLI session\n"
            "[bold]auth status[/bold]           Validate current token\n"
            "[bold]show destinations[/bold]     List webhook destinations\n"
            "[bold]destinations create --name N --url HTTPS_URL[/bold]   Add receiver\n"
            "[bold]destinations update UUID --pause[/bold]   Pause a receiver\n"
            "[bold]show events[/bold]           View recent events\n"
            "[bold]events list --status failed[/bold]   Filter delivery history\n"
            "[bold]events show UUID[/bold]      Inspect a delivery and attempts\n"
            "[bold]events send DEST_UUID --wait[/bold]    Send one signed delivery test\n"
            "[bold]metrics --days 7[/bold]      Inspect queue health and delivery results\n"
            "[bold]actions list[/bold]          List available actions\n"
            "[bold]actions context[/bold]       View action inputs and current settings\n"
            "[bold]actions preview ACTION --input-file FILE[/bold]   Preview an action\n"
            "[bold]actions apply ACTION --input-file FILE[/bold]     Confirm an action\n"
            "[bold]events export[/bold]        Export redacted event records\n"
            "[bold]status --pipeline[/bold]    Check API and delivery readiness\n"
            "[bold]show billing[/bold]          View plan and credits\n"
            "[bold]show payments[/bold]         View payment history\n"
            "[bold]listen 8000 --path /webhooks --source UUID[/bold]   Local forwarding (restricted preview)\n"
            "[bold]show sources[/bold]          Inspect incoming sources\n"
            "[bold]show keys[/bold]             List masked keys\n"
            "[bold]json projects list[/bold]    Print the complete JSON response\n"
            "[bold]history[/bold]               View session command history\n"
            "[bold]clear[/bold]                 Clear screen\n"
            "[bold]exit[/bold]                  Close this console\n\n"

        )

    def _show_options(self) -> None:
        project = self.project or "none"
        rows = [
            ["Environment", self.environment],
            ["API", self.session.origin],
            ["API version", self.session.api_version],
            ["Project", project],
            ["Authenticated token", "configured" if self._current_token() else "missing"],
        ]
        cli._table(_FakeContext(self.session), "Session options", ["Setting", "Value"], rows)

    def _history(self) -> None:
        commands = list(self.history.get_strings())
        if not commands:
            self._write("[dim]No safe commands in history.[/dim]")
            return
        for i, command in enumerate(reversed(commands[-20:]), 1):
            self._write(f"[dim]{i:>3}[/dim]  {cli._escaped(command)}")

    def _set_environment(self, target: str) -> None:
        if target not in cli.ORIGINS:
            raise cli.CLIError("Use 'set env dev' or 'set env production'.")
        self.session.environment = target
        self.session.origin = self.origins[target]
        self.session.api_version = self.versions[target]
        self.project = _saved_project(target)
        self.session.project = self.project
        self._write(
            f"[green]✓[/green] Environment: [bold]{target}[/bold] "
            f"(API {self.session.api_version}, {_env_hint(self._current_token())})"
        )

    def _legacy_login(self) -> None:
        # getpass does not echo, and is not part of the PromptSession history.
        try:
            # getpass normally degrades to VISIBLE input on unsupported terminals.
            # Treat that warning as an exception before it can read a credential.
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                token = getpass.getpass("Control token (hidden): ").strip()
        except getpass.GetPassWarning:
            raise cli.CLIError(
                "Cannot hide token input on this terminal. Authentication cancelled."
            ) from None
        except (KeyboardInterrupt, EOFError):
            raise cli.CLIError("Authentication cancelled.") from None
        if (
            not token.startswith("whrctl_")
            or not 16 <= len(token) <= 512
            or any(ch.isspace() for ch in token)
        ):
            raise cli.CLIError("Expected a valid Control API management token.")
        previous = self.tokens.get(self.environment)
        logged_out = self.environment in self.logged_out
        self.tokens[self.environment] = token
        self.logged_out.discard(self.environment)
        try:
            with self._token_scope():
                info = cli._request(self.session, self.session.route("/control/v2/me/"))
        except (cli.CLIError, ValueError, TypeError):
            if previous is None:
                self.tokens.pop(self.environment, None)
            else:
                self.tokens[self.environment] = previous
            if logged_out:
                self.logged_out.add(self.environment)
            raise cli.CLIError("Token verification failed for this environment.") from None
        account = (info.get("user") or {}).get("email") if isinstance(info, dict) else None
        if account:
            self._write(f"[green]✓[/green] Authenticated as {cli._escaped(account)}")
        else:
            self._write("[green]✓[/green] Management token verified.")

    def _browser_login(self, *, no_browser=False) -> None:
        cli._browser_login(self.session, no_browser=no_browser)
        self.tokens.pop(self.environment, None)
        self.logged_out.discard(self.environment)

    def _logout(self) -> None:
        if self.environment not in self.tokens:
            cli._browser_logout(self.session)
        self.tokens.pop(self.environment, None)
        self.logged_out.add(self.environment)
        self._write("[green]✓[/green] Signed out for this console environment.")

    def _execute_cli(self, args: list[str], *, json_output: bool = False) -> None:
        """Invoke explicitly allowed Click/Typer commands, never a shell."""
        if not _allowed_cli(args):
            raise cli.CLIError("Unknown or unavailable command. Type 'help'.")
        group = args[0]
        action = args[1] if len(args) > 1 else None
        if _requires_project(group, action) and not self.project:
            raise cli.CLIError("No project selected. Run 'show projects' then 'use 1' or 'use UUID'.")
        if _requires_token(group, action) and not self._current_token():
            raise cli.CLIError("No management token for this environment. Run 'auth login'.")
        if args[:2] == ["events", "show"] and len(args) == 2:
            raise cli.CLIError("Usage: events show EVENT_UUID.")
        if args[:2] == ["events", "send"] and _missing_send_destination(args):
            raise cli.CLIError("Usage: events send DESTINATION_UUID [--wait].")
        options = [
            "--env", self.environment, "--api-url", self.session.origin,
            "--api-version", self.session.api_version,
        ]
        if self.project:
            options += ["--project", self.project]
        if json_output:
            options.append("--json")
        try:
            with self._token_scope():
                self.click_command.main(
                    args=[*options, *args],
                    prog_name="hookstride",
                    standalone_mode=False,
                )
        except click.exceptions.Exit as exc:
            # The nested CLI must never terminate the interactive console.
            if exc.exit_code == 0:
                return
            # 'status' already displayed a red Offline panel.
            if group == "status" and not json_output and exc.exit_code == 1:
                return
            raise cli.CLIError("Invalid command arguments. Type 'help'.") from None
        except SystemExit as exc:
            # Some Typer/Click error paths raise SystemExit instead of Exit.
            # Do not let them unwind run() and clear in-memory authentication.
            if exc.code in (0, None):
                return
            raise cli.CLIError("Invalid command arguments. Type 'help'.") from None
        except (click.ClickException, click.Abort):
            # Click errors can quote user-provided arguments; don't echo them.
            raise cli.CLIError("Invalid command arguments. Type 'help'.") from None
        if args[:2] == ["projects", "use"]:
            # The CLI resolves numeric choices against the authorized project
            # list, validates the project, and persists its *UUID* only.
            self.project = _saved_project(self.environment)
            self.session.project = self.project

    def execute_line(self, line: str) -> bool:
        """Run one input line. False means exit; all other outcomes continue."""
        line = line.strip()
        if not line:
            return True
        try:
            parts = shlex.split(line, posix=True)
            if not parts:
                return True
            command = parts[0].lower()
            if command in {"exit", "quit"} and len(parts) == 1:
                return False
            if command in {"help", "?"} and len(parts) == 1:
                self._show_help()
            elif command == "clear" and len(parts) == 1:
                self.session.console.clear()
            elif command == "history" and len(parts) == 1:
                self._history()
            elif command == "back" and len(parts) == 1:
                self.project = None
                self.session.project = None
                self._write("[dim]Project context cleared. Run 'show projects' then 'use 1' or 'use UUID'.[/dim]")
            elif command == "set" and len(parts) == 3 and parts[1].lower() == "env":
                self._set_environment(parts[2].lower())
            elif command == "set" and len(parts) == 3 and parts[1].lower() == "project":
                self._execute_cli(["projects", "use", parts[2]])
            elif command == "use" and len(parts) == 2:
                self._execute_cli(["projects", "use", parts[1]])
            elif command == "auth" and parts[1:] == ["login"]:
                self._browser_login()
            elif command == "auth" and parts[1:] == ["login", "--no-browser"]:
                self._browser_login(no_browser=True)
            elif command == "auth" and parts[1:] == ["login", "--with-token"]:
                self._legacy_login()
            elif command == "auth" and len(parts) == 2 and parts[1] == "logout":
                self._logout()
            elif command == "show" and len(parts) == 2:
                target = SHOW_TARGETS.get(parts[1].lower(), ())
                if target is None:
                    self._show_options()
                elif target:
                    self._execute_cli(list(target))
                else:
                    raise cli.CLIError("Unknown display target. Type 'help'.")
            elif command == "json" and len(parts) > 1:
                self._execute_cli(parts[1:], json_output=True)
            else:
                self._execute_cli(parts)
        except ValueError:
            self._error("Invalid command syntax. Type 'help'.")
        except cli.CLIError as exc:
            self._error(str(exc))
        except (click.ClickException, click.Abort, click.exceptions.Exit):
            self._error("Invalid command arguments. Type 'help'.")
        return True

    def run(self) -> None:
        self._write(
            f"\n[bold cyan]HOOKSTRIDE[/bold cyan] [dim]CONSOLE v{cli.VERSION}[/dim]\n"
            "[dim]Type 'help' for commands, 'auth login' for browser sign-in, "
            "or 'exit' to quit.[/dim]\n"
        )
        terminal = PromptSession(
            history=self.history,
            completer=self.completer,
            complete_while_typing=False,
        )
        try:
            while True:
                tag = self.environment
                if self.project:
                    tag += ":" + self.project[:8]
                prompt = FormattedText(
                    [("ansicyan bold", "hookstride"),
                     ("", " ["), ("ansigreen", tag), ("", "] > ")]
                )
                try:
                    line = terminal.prompt(prompt)
                except KeyboardInterrupt:
                    self._write("[dim]Interrupted; type 'exit' to quit.[/dim]")
                    continue
                except EOFError:
                    break
                if not self.execute_line(line):
                    break
        finally:
            self.tokens.clear()
            self.logged_out.clear()
            self._write("[dim]Console closed.[/dim]")


class _FakeContext:
    def __init__(self, obj: cli.Session) -> None:
        self.obj = obj


def _env_hint(token: str | None) -> str:
    return "token configured" if token else "run 'auth login' to authenticate"


def _allowed_cli(parts: list[str]) -> bool:
    if not parts:
        return False
    if parts[0] in {"listen", "metrics", "status"}:
        return True
    if parts[0] in ROOT_COMMANDS:
        return len(parts) == 1
    return (
        len(parts) >= 2
        and parts[0] in ALLOWED_COMMANDS
        and parts[1] in ALLOWED_COMMANDS[parts[0]]
    )


def _requires_project(group: str, action: str | None) -> bool:
    return group in {
        "destinations", "keys", "events", "billing", "incoming", "listen",
    } or group in {"stats", "metrics"}


def _requires_token(group: str, action: str | None) -> bool:
    return (group != "status" and not (group == "config" and action == "show")
            and not (group == "events" and action == "send"))


def run_console(session: cli.Session) -> None:
    if session.json_output:
        raise cli.CLIError("Interactive console does not support --json; use 'json COMMAND' inside it.")
    if not os.isatty(0):
        raise cli.CLIError(
            "Interactive console requires a terminal. Use direct Hookstride CLI commands in scripts."
        )
    HookstrideConsole(session).run()
