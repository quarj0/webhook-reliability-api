"""Hookstride CLI: project-scoped Control API management.

Commands use Control API tokens. This module never persists a token.
"""

from __future__ import annotations

import contextlib
import getpass
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
import uuid
import warnings
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import typer
from rich.cells import cell_len
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.text import Text

from . import __version__

VERSION = __version__
PAYLOAD_LIMITS = {"v1": 64 * 1024, "v2": 256 * 1024}
DEFAULT_API_VERSIONS = {"production": "v2", "dev": "v2"}
PUBLIC_PROBE_PATHS = {"/health/", "/ready/", "/status/", "/api/v2/health/"}
DELIVERY_STATUSES = frozenset({"pending", "delivering", "delivered", "failed"})
CREDIT_HOLD_STATUSES = frozenset({"held_for_credits", "expired_for_credits"})
ORIGINS = {
    "dev": "https://api-dev.hookstride.com",
    "production": "https://api.hookstride.com",
}
app = typer.Typer(
    help="Manage webhook delivery, projects and destinations with Hookstride.",
    add_completion=False,
    no_args_is_help=False,
    pretty_exceptions_show_locals=False,
)
auth_app = typer.Typer(help="Check Control API authentication.")
projects_app = typer.Typer(help="List, create, update and select workspace projects.")
destinations_app = typer.Typer(help="List, create and update webhook destinations.")
events_app = typer.Typer(help="Send webhook events and inspect delivery history.")
billing_app = typer.Typer(help="View project billing and payment history.")
incoming_app = typer.Typer(help="View incoming webhook configuration where available.")
keys_app = typer.Typer(help="View project API key metadata.")
config_app = typer.Typer(help="Inspect local CLI configuration.")
actions_app = typer.Typer(help="Preview and confirm actions available to your account.")
app.add_typer(auth_app, name="auth")
app.add_typer(projects_app, name="projects")
app.add_typer(destinations_app, name="destinations")
app.add_typer(events_app, name="events")
app.add_typer(billing_app, name="billing")
app.add_typer(incoming_app, name="incoming")
app.add_typer(keys_app, name="keys")
app.add_typer(config_app, name="config")
app.add_typer(actions_app, name="actions")


class CLIError(Exception):
    """An error safe to display without leaking credentials."""


class Session:
    def __init__(
        self,
        environment: str,
        api_url: str | None,
        project: str | None,
        json_output: bool,
        no_color: bool,
        api_version: str | None = None,
    ) -> None:
        if environment not in ORIGINS:
            raise CLIError("Choose --env dev or --env production.")
        self.environment = environment
        self.api_version = api_version if api_version is not None else DEFAULT_API_VERSIONS[environment]
        if self.api_version not in PAYLOAD_LIMITS:
            raise CLIError("Choose --api-version v1 or v2.")
        self.origin = _origin(api_url or ORIGINS[environment])
        self.project = _uuid(project) if project else None
        self.json_output = json_output
        self.console = Console(
            stderr=False,
            no_color=no_color or json_output,
            force_terminal=False if json_output else None,
        )


    def route(self, template: str) -> str:
        """Resolve an internal canonical route once, before any network operation."""
        if not template.startswith(("/control/v2/", "/api/v2/")):
            raise CLIError("Unsupported API route template.")
        return template.replace("/v2/", f"/{self.api_version}/", 1)


def _origin(value: str) -> str:
    try:
        parts = urlsplit(value)
        # urlsplit accepts malformed ports unless the port property is accessed.
        port = parts.port
        hostname = parts.hostname
    except ValueError:
        raise CLIError(
            "Invalid API origin. Specify a hostname and valid port."
        ) from None
    if (
        not hostname
        or port == 0
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.path not in ("", "/")
    ):
        raise CLIError("API URL must be an origin, without path, credentials or query.")
    if parts.scheme != "https" and not (
        parts.scheme == "http" and hostname in ("localhost", "127.0.0.1", "::1")
    ):
        raise CLIError("Use HTTPS for remote APIs; HTTP is allowed only on loopback.")
    return value.rstrip("/")


def _uuid(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError) as exc:
        raise CLIError("Expected a valid UUID.") from exc


def _config_file() -> Path:
    configured = os.environ.get("HOOKSTRIDE_CONFIG_FILE")
    return (
        Path(configured).expanduser()
        if configured
        else (Path.home() / ".config" / "hookstride" / "settings.json")
    )


def _read_config() -> dict[str, Any]:
    path = _config_file()
    try:
        if not path.exists():
            return {}
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, ValueError) as exc:
        raise CLIError("Cannot read Hookstride CLI settings.") from exc


def _save_project(env: str, project_id: str) -> None:
    settings = _read_config()
    profiles = settings.setdefault("projects", {})
    if not isinstance(profiles, dict):
        profiles = settings["projects"] = {}
    profiles[env] = project_id
    path = _config_file()
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Replace atomically: don't truncate a working config if interrupted.
        # The temporary file is owner-only, and never contains auth tokens.
        fd, temporary = tempfile.mkstemp(prefix=".settings-", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(settings, stream, indent=2, sort_keys=True)
            stream.write("\n")
        os.replace(temporary, path)
    except OSError as exc:
        raise CLIError("Cannot save Hookstride CLI settings.") from exc
    finally:
        if temporary is not None:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary)


def _session(ctx: typer.Context) -> Session:
    return ctx.obj


def _project(ctx: typer.Context) -> str:
    session = _session(ctx)
    if session.project:
        return session.project
    saved = _read_config().get("projects", {})
    selected = saved.get(session.environment) if isinstance(saved, dict) else None
    if not selected:
        raise CLIError(
            "Select a project with 'hookstride projects use UUID' or --project UUID."
        )
    return _uuid(selected)


def _token(session: Session | None = None) -> str:
    token = os.environ.get("HOOKSTRIDE_CONTROL_TOKEN", "").strip()
    if token:
        if token.startswith("whrctl_"):
            return token
        raise CLIError("Invalid managed Control API token.")
    if session is not None:
        from .device_auth import DeviceAuthError, load_credential
        try:
            saved = load_credential(session)
        except DeviceAuthError as exc:
            raise CLIError(str(exc)) from None
        if saved is not None:
            if saved.usable:
                return saved.token
            raise CLIError("Your CLI session expired. Run 'hookstride auth login'.")
    raise CLIError("Sign in with 'hookstride auth login' or provide a managed Control API token securely.")


def _hold_deadline(value: Any) -> datetime | None:
    # The API serializes an RFC3339 timestamp; require a real timezone-aware
    # instant (Z or a numeric offset) and reject arbitrary/naive text.
    if not isinstance(value, str) or len(value) > 40 or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", value
    ):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.utcoffset() is not None else None
    except ValueError:
        return None


def _valid_event_result(data: Any, api_version: str) -> bool:
    if not isinstance(data, dict):
        return False
    status = data.get("status")
    event_id = data.get("id")
    if not isinstance(status, str) or not isinstance(event_id, str):
        return False
    try:
        _uuid(event_id)
    except CLIError:
        return False
    if status in DELIVERY_STATUSES:
        return True
    return (
        api_version == "v2"
        and status in CREDIT_HOLD_STATUSES
        and _hold_deadline(data.get("credit_hold_expires_at")) is not None
    )


def _request(
    session: Session,
    path: str,
    *,
    authenticate: bool = True,
    params: dict[str, Any] | None = None,
    method: str = "GET",
    json_body: dict[str, Any] | None = None,
    auth_token: str | None = None,
    submission_key: str | None = None,
) -> Any:
    # Select the API version once from explicit client configuration. Never
    # probe-and-fallback or resend a request to another API version.
    if path in PUBLIC_PROBE_PATHS:
        if path == "/api/v2/health/" and session.api_version != "v2":
            raise CLIError("Unsupported API route for the selected version.")
        if authenticate or auth_token is not None or method != "GET":
            raise CLIError("Service probes must be unauthenticated GET requests.")
    elif not (
        authenticate
        and path.startswith((f"/api/{session.api_version}/", f"/control/{session.api_version}/"))
        and "//" not in path
        and all(
            part and all(ch.isascii() and (ch.isalnum() or ch in "-_") for ch in part)
            for part in path.strip("/").split("/")
        )
    ):
        raise CLIError("Unsupported API route for the selected version.")
    if method not in {"GET", "POST", "PATCH"}:
        raise CLIError("Unsupported API request method.")
    if path.startswith(f"/api/{session.api_version}/") and path not in PUBLIC_PROBE_PATHS:
        if not auth_token or not auth_token.startswith("whrk_"):
            raise CLIError("Project delivery API key required for this operation.")
    elif path.startswith(f"/control/{session.api_version}/") and auth_token is not None:
        raise CLIError("Management operations require a Control API token.")
    headers = {"Accept": "application/json"}
    if submission_key is not None:
        if method != "POST" or path != f"/api/{session.api_version}/events/":
            raise CLIError("Idempotency is only available for event submission.")
        headers["Idempotency-Key"] = submission_key
        if session.api_version == "v2":
            headers["X-Hookstride-Accept-Held-Events"] = "1"
    if authenticate:
        headers["Authorization"] = "Bearer " + (auth_token if auth_token is not None else _token(session))
    try:
        with httpx.Client(
            base_url=session.origin,
            headers=headers,
            timeout=15,
            follow_redirects=False,
        ) as client:
            if method == "GET":
                response = client.get(path, params=params)
            else:
                response = client.request(method, path, json=json_body)
    except (httpx.HTTPError, httpx.InvalidURL, ImportError, ValueError):
        # Never print provider errors: transport exceptions may include headers.
        raise CLIError(
            "Unable to reach the Hookstride API. Check the URL and connection."
        ) from None
    if response.status_code == 401:
        if auth_token is not None:
            raise CLIError("Delivery API key rejected. Check that the project's delivery key is valid.")
        raise CLIError(
            "Authentication rejected. Check that your control token is valid."
        )
    if response.status_code == 403:
        raise CLIError("Access denied for this account or project (HTTP 403).")
    if response.status_code == 404:
        if path == "/api/v2/health/":
            raise CLIError("API v2 is unavailable at this origin (HTTP 404).")
        raise CLIError("Resource not found or not enabled for this project (HTTP 404).")
    if not 200 <= response.status_code < 300:
        raise CLIError(f"API request failed (HTTP {response.status_code}).")
    try:
        data = response.json()
        if submission_key is not None:
            allowed_codes = {200, 201, 202} if session.api_version == "v2" else {200, 201}
            if response.status_code not in allowed_codes or not _valid_event_result(data, session.api_version):
                raise CLIError("Unexpected event acceptance response.")
            # New held acceptance is 202; 200 may be a duplicate receipt.
            # New funded acceptance is 201 and cannot be held or expired.
            status = data["status"]
            if (response.status_code == 202 and status != "held_for_credits") or (
                response.status_code == 201 and status in CREDIT_HOLD_STATUSES
            ):
                raise CLIError("Unexpected event acceptance response.")
        return data
    except (ValueError, RecursionError) as exc:
        raise CLIError("API returned a non-JSON response.") from exc


def _print(ctx: typer.Context, data: Any) -> None:
    session = _session(ctx)
    if session.json_output:
        # ASCII escapes prevent C1/bidi controls from reaching the terminal
        # while retaining all original JSON values for scripts.
        typer.echo(json.dumps(data, indent=2, ensure_ascii=True))
    else:
        session.console.print_json(data=data)


def _safe_terminal_text(value: Any) -> str:
    """Display untrusted values without executable terminal or bidi controls.

    Rich escaping handles markup, but not ESC/C1/OSC/CSI control sequences.
    Make control/format characters visible as literal Unicode escapes before
    any response field reaches a console renderer. Keep API/JSON values intact.
    """
    safe = []
    for char in str(value):
        number = ord(char)
        if unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"}:
            if number <= 0xFF:
                safe.append(f"\\x{number:02x}")
            elif number <= 0xFFFF:
                safe.append(f"\\u{number:04x}")
            else:
                safe.append(f"\\U{number:08x}")
        else:
            safe.append(char)
    return "".join(safe)


def _plain(value: Any) -> Text:
    return Text("—" if value is None or value == "" else _safe_terminal_text(value))


def _escaped(value: Any) -> str:
    """Render API-controlled values literally inside Rich markup templates."""
    return escape(str(_plain(value)))


def _colored_status(value: Any) -> Text:
    label = _safe_terminal_text(value or "unknown")
    style = {
        "active": "green",
        "delivered": "green",
        "succeeded": "green",
        "success": "green",
        "failed": "red",
        "revoked": "red",
        "abandoned": "yellow",
        "pending": "yellow",
        "delivering": "cyan",
        "held_for_credits": "yellow",
        "expired_for_credits": "red",
    }.get(label.lower(), "white")
    if label in {"held_for_credits", "expired_for_credits"}:
        label = label.replace("_", " ")
    return Text(label.upper(), style=style)


def _table(
    ctx: typer.Context,
    title: str,
    columns: list[str],
    rows: list[list[Any]],
    *,
    status_column: int | None = None,
) -> None:
    """Render Metasploit-style columns without borders or wrapped identifiers."""
    session = _session(ctx)
    if not rows:
        session.console.print(f"[dim]No {title.lower()} found.[/dim]")
        return

    styled_rows = [
        [
            _colored_status(value) if i == status_column else _plain(value)
            for i, value in enumerate(values)
        ]
        for values in rows
    ]
    widths = [
        max(cell_len(header), *(row[i].cell_len for row in styled_rows))
        for i, header in enumerate(columns)
    ]
    gap = 2
    available = max(20, session.console.width - 1)

    # Keep names, dates, plans and statuses readable. On narrow terminals,
    # trim identifiers/references first instead of wrapping them across lines.
    priority = [
        (
            100
            if ("id" in header.lower() or "reference" in header.lower())
            else 50 if header.lower() in {"url", "error"} else 0
        )
        for header in columns
    ]
    minimums = [
        min(width, 8 if priority[i] == 100 else 4) for i, width in enumerate(widths)
    ]
    while sum(widths) + gap * (len(widths) - 1) > available:
        candidates = [i for i in range(len(widths)) if widths[i] > minimums[i]]
        if not candidates:
            break
        index = max(candidates, key=lambda i: (priority[i], widths[i] - minimums[i]))
        widths[index] -= 1

    session.console.print(title, highlight=False)
    session.console.print("=" * cell_len(title), highlight=False)

    def row_text(values: list[Text]) -> Text:
        result = Text()
        for i, value in enumerate(values):
            if i:
                result.append(" " * gap)
            rendered = value.copy()
            rendered.truncate(widths[i], overflow="ellipsis")
            result.append(rendered)
            if i < len(values) - 1:
                result.append(" " * max(0, widths[i] - rendered.cell_len))
        return result

    session.console.print(row_text([Text(col) for col in columns]), highlight=False)
    session.console.print(
        row_text([Text("-" * size) for size in widths]), highlight=False
    )
    for values in styled_rows:
        session.console.print(row_text(values), highlight=False)


def _date(value: Any) -> str:
    return str(value or "—")[:19].replace("T", " ")


def _entries(data: Any, label: str) -> list[dict[str, Any]]:
    items = data.get("results") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise CLIError(f"Unexpected API response for {label}.")
    return [entry for entry in items if isinstance(entry, dict)]


def _print_or_table(
    ctx: typer.Context,
    data: Any,
    title: str,
    columns: list[str],
    rows: list[list[Any]],
    *,
    status_column: int | None = None,
) -> None:
    if _session(ctx).json_output:
        _print(ctx, data)
    else:
        _table(ctx, title, columns, rows, status_column=status_column)


@app.command("console")
def console_entry(ctx: typer.Context) -> None:
    """Open the interactive Hookstride console."""
    from .console import run_console

    run_console(_session(ctx))


@app.callback(invoke_without_command=True)
def root(
    ctx: typer.Context,
    env: str = typer.Option("production", "--env", help="production (default) or dev."),
    api_version: str | None = typer.Option(
        None, "--api-version", help="v1 or v2; default v2 for production and dev."
    ),
    api_url: str | None = typer.Option(
        None, "--api-url", help="Override the API origin."
    ),
    project: str | None = typer.Option(
        None, "--project", help="Project UUID override."
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Machine-readable JSON, no styling."
    ),
    no_color: bool = typer.Option(False, "--no-color", help="Disable ANSI colors."),
    version: bool = typer.Option(
        False, "--version", is_eager=True, help="Show CLI version."
    ),
) -> None:
    if version:
        typer.echo(f"hookstride {VERSION}")
        raise typer.Exit()
    try:
        ctx.obj = Session(env, api_url, project, json_output, no_color, api_version)
    except CLIError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if ctx.invoked_subcommand is None:
        _session(ctx).console.print(
            Panel.fit(
                "[bold cyan]HOOKSTRIDE[/bold cyan]  [dim]CLI[/dim]\n"
                "[green]●[/green] Webhook delivery, from your terminal\n\n"
                "Start with [bold]hookstride auth status[/bold] or "
                "[bold]hookstride projects list[/bold].\n"
                "Run [bold]hookstride --help[/bold] for all commands.",
                border_style="cyan",
            )
        )


def _v2_health_ready(receipt: object, origin: str) -> bool:
    """Accept legacy and sanitized public shapes without trusting a custom origin's weaker shape."""
    if not isinstance(receipt, dict):
        return False
    if receipt == {"status": "ok", "runtime": "go", "api_version": "v2"}:
        return True
    canonical = {value for host in ORIGINS.values() for value in (host, host + ":443")}
    return origin.lower() in canonical and receipt == {"status": "ok", "api_version": "v2"}


@app.command("status")
def status(ctx: typer.Context, pipeline: bool = typer.Option(False, "--pipeline", help="Also check delivery-worker readiness.")) -> None:
    """Check service readiness; also verify v2 health when v2 is selected."""
    session = _session(ctx)
    try:
        paths = {"health": "/health/", "ready": "/ready/"}
        if session.api_version == "v2":
            paths["api_v2"] = "/api/v2/health/"
        if pipeline:
            paths["pipeline"] = "/status/"
        checks = {label: _request(session, path, authenticate=False) for label, path in paths.items()}
        health = checks["health"]
        readiness = checks["ready"]
        online = (
            isinstance(health, dict)
            and health.get("status") in {"ok", "healthy"}
            and isinstance(readiness, dict)
            and readiness.get("status") == "ready"
            and (session.api_version == "v1" or _v2_health_ready(checks["api_v2"], session.origin))
            and (not pipeline or isinstance(checks.get("pipeline"), dict)
                 and checks["pipeline"].get("status") == "operational")
            and (
                not isinstance(readiness.get("checks"), dict)
                or all(value is True for value in readiness["checks"].values())
            )
        )
    except CLIError:
        if session.json_output:
            raise
        online = False
    if session.json_output:
        _print(ctx, checks)
        if not online:
            raise typer.Exit(code=1)
        return
    color = "green" if online else "red"
    label = "Online" if online else "Offline"
    session.console.print(
        Panel.fit(
            f"[{color}]● {label}[/{color}]", title="Hookstride", border_style=color
        )
    )
    if not online:
        raise typer.Exit(code=1)


def _browser_login(session: Session, *, no_browser=False) -> None:
    from .device_auth import DeviceAuthError, login
    if (os.environ.get("HOOKSTRIDE_CONTROL_TOKEN", "").strip()
            or os.environ.get(f"HOOKSTRIDE_{session.environment.upper()}_CONTROL_TOKEN", "").strip()):
        raise CLIError("Unset the environment-managed Control token before browser sign-in.")
    try:
        login(session, lambda message: session.console.print(_escaped(message)), no_browser=no_browser)
    except DeviceAuthError as exc:
        raise CLIError(str(exc)) from None


def _browser_logout(session: Session) -> bool:
    from .device_auth import DeviceAuthError, logout
    try:
        return logout(session)
    except DeviceAuthError as exc:
        raise CLIError(str(exc)) from None


@auth_app.command("login")
def auth_login(ctx: typer.Context, no_browser: bool = typer.Option(False, "--no-browser")) -> None:
    """Sign in through a secure browser approval without entering a Control token."""
    session = _session(ctx)
    if session.json_output:
        raise CLIError("Browser sign-in is interactive; omit --json.")
    _browser_login(session, no_browser=no_browser)


@auth_app.command("logout")
def auth_logout(ctx: typer.Context) -> None:
    """Revoke and clear your saved browser CLI session; leave automation tokens alone."""
    session = _session(ctx)
    removed = _browser_logout(session)
    if session.json_output:
        _print(ctx, {"logged_out": removed})
    else:
        session.console.print("Signed out." if removed else "No saved CLI session. Environment-managed tokens are unchanged.")


@auth_app.command("status")
def auth_status(ctx: typer.Context) -> None:
    """Verify your Control API token without printing it."""
    data = _request(_session(ctx), _session(ctx).route("/control/v2/me/"))
    if _session(ctx).json_output:
        # Authentication status never needs to dump membership/user PII.
        _print(ctx, {"authenticated": True, "email": data.get("user", {}).get("email")})
        return
    user = data.get("user", {})
    _session(ctx).console.print(
        Panel.fit(
            f"[green]✓ Authenticated[/green]\n"
            f"Account: {_escaped(user.get('email'))}\n"
            f"Workspace memberships: {len(data.get('memberships', []))}",
            title="Control API",
            border_style="green",
        )
    )


def _ordered_projects(data: Any) -> list[dict[str, Any]]:
    """The same deterministic order is used for display and numbered selection."""
    return sorted(
        _entries(data, "projects"),
        key=lambda p: (
            str(p.get("name") or "").casefold(),
            str(p.get("account_name") or "").casefold(),
            str(p.get("id") or ""),
        ),
    )


def _resolve_project_choice(session: Session, value: str) -> str:
    """Accept a full UUID or a current, 1-based position from the project list."""
    if value.isascii() and value.isdecimal():
        items = _ordered_projects(_request(session, session.route("/control/v2/projects/")))
        number = int(value)
        if number < 1 or number > len(items):
            raise CLIError(
                f"Project number must be between 1 and {len(items)}. "
                "Run 'projects list' to check available projects."
            )
        return _uuid(str(items[number - 1].get("id") or ""))
    return _uuid(value)


@projects_app.command("list")
def projects_list(ctx: typer.Context) -> None:
    """List projects accessible to the signed-in account."""
    data = _request(_session(ctx), _session(ctx).route("/control/v2/projects/"))
    items = _ordered_projects(data)
    _print_or_table(
        ctx,
        data,
        "Projects",
        ["#", "Name", "Workspace", "Role", "Plan", "Project ID"],
        [
            [
                index,
                p.get("name"),
                p.get("account_name"),
                p.get("role"),
                (p.get("subscription") or {}).get("plan_code"),
                p.get("id"),
            ]
            for index, p in enumerate(items, start=1)
        ],
    )


@projects_app.command("use")
def projects_use(
    ctx: typer.Context, project_id: str = typer.Argument(..., help="Project number from 'projects list' or full UUID.")
) -> None:
    """Choose a default project for this environment (only saves its UUID)."""
    session = _session(ctx)
    project_id = _resolve_project_choice(session, project_id)
    data = _request(session, session.route(f"/control/v2/projects/{project_id}/"))
    _save_project(session.environment, project_id)
    if session.json_output:
        _print(ctx, {"selected_project": project_id, "name": data.get("name")})
    else:
        session.console.print(
            f"[green]✓[/green] Using [bold]{_escaped(data.get('name'))}[/bold] "
            f"({project_id}) in {session.environment}."
        )


@destinations_app.command("list")
def destinations_list(ctx: typer.Context, page: int = typer.Option(1, min=1)) -> None:
    """List the selected project's outgoing destinations."""
    project = _project(ctx)
    data = _request(
        _session(ctx),
        _session(ctx).route(f"/control/v2/projects/{project}/destinations/"),
        params={"page": page},
    )
    items = _entries(data, "destinations")
    _print_or_table(
        ctx,
        data,
        "Destinations",
        ["Name", "URL", "Active", "Destination ID"],
        [
            [
                x.get("name"),
                x.get("url"),
                "yes" if x.get("is_active") else "no",
                x.get("id"),
            ]
            for x in items
        ],
    )


def _name(value: str, label: str) -> str:
    value = value.strip()
    if not value or len(value) > 120:
        raise CLIError(f"{label} must be between 1 and 120 characters.")
    return value


def _webhook_url(value: str) -> str:
    """Basic local validation; the server also enforces public-URL SSRF policy."""
    if len(value) > 500:
        raise CLIError("Destination URL must not exceed 500 characters.")
    try:
        url = urlsplit(value)
        port = url.port
        hostname = url.hostname
    except ValueError:
        raise CLIError("Invalid destination HTTPS URL.") from None
    if (
        url.scheme != "https"
        or not hostname
        or port == 0
        or url.username
        or url.password
        or url.fragment
        or any(ch.isspace() for ch in value)
    ):
        raise CLIError("Destination must have a valid public HTTPS URL without credentials or fragment.")
    return value


def _result(ctx: typer.Context, title: str, data: Any, *, secret: str | None = None) -> None:
    if not isinstance(data, dict):
        raise CLIError("Unexpected API response.")
    if _session(ctx).json_output:
        _print(ctx, data)
        return
    session = _session(ctx)
    session.console.print(f"[green]✓[/green] {title}")
    for key in ("id", "name", "slug", "url", "is_active", "account_name"):
        if key in data:
            session.console.print(f"  {key.replace('_', ' ').title()}: {_escaped(data[key])}")
    if secret is not None:
        # Shown once and never saved to the CLI config or command history.
        session.console.print("[yellow]Signing secret (save this now; it cannot be retrieved later):[/yellow]")
        session.console.print(_plain(secret), highlight=False)


@projects_app.command("create")
def projects_create(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name", help="New project name."),
    account: str = typer.Option(..., "--account", help="Workspace account UUID from projects list."),
    slug: str | None = typer.Option(None, "--slug", help="Optional project slug."),
) -> None:
    """Create a project in a workspace where you are an admin or owner."""
    payload = {"account_id": _uuid(account), "name": _name(name, "Project name")}
    if slug is not None:
        if not slug.strip():
            raise CLIError("Project slug cannot be blank.")
        payload["slug"] = slug.strip()
    data = _request(_session(ctx), _session(ctx).route("/control/v2/projects/"), method="POST", json_body=payload)
    _result(ctx, "Project created", data)


@projects_app.command("update")
def projects_update(
    ctx: typer.Context,
    project_id: str = typer.Argument(..., help="Project UUID."),
    name: str | None = typer.Option(None, "--name", help="New project name."),
    slug: str | None = typer.Option(None, "--slug", help="New project slug."),
) -> None:
    """Rename a project or update its slug (admin/owner only)."""
    changes: dict[str, Any] = {}
    if name is not None:
        changes["name"] = _name(name, "Project name")
    if slug is not None:
        if not slug.strip():
            raise CLIError("Project slug cannot be blank.")
        changes["slug"] = slug.strip()
    if not changes:
        raise CLIError("Specify --name and/or --slug.")
    project_id = _uuid(project_id)
    data = _request(
        _session(ctx), _session(ctx).route(f"/control/v2/projects/{project_id}/"),
        method="PATCH", json_body=changes,
    )
    _result(ctx, "Project updated", data)


@destinations_app.command("create")
def destinations_create(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name", help="Destination name."),
    url: str = typer.Option(..., "--url", help="Public HTTPS webhook receiver."),
) -> None:
    """Create a destination and display its signing secret exactly once."""
    project = _project(ctx)
    data = _request(
        _session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/destinations/"),
        method="POST", json_body={"name": _name(name, "Destination name"), "url": _webhook_url(url)},
    )
    if not isinstance(data, dict) or not isinstance(data.get("destination"), dict):
        raise CLIError("Unexpected destination creation response.")
    secret = data.get("signing_secret")
    if not isinstance(secret, str) or not secret:
        raise CLIError("Destination created but the signing secret was not returned. Rotate it in the dashboard.")
    if _session(ctx).json_output:
        _print(ctx, data)
    else:
        _result(ctx, "Destination created", data["destination"], secret=secret)


@destinations_app.command("update")
def destinations_update(
    ctx: typer.Context,
    destination_id: str = typer.Argument(..., help="Destination UUID."),
    name: str | None = typer.Option(None, "--name", help="New destination name."),
    url: str | None = typer.Option(None, "--url", help="New public HTTPS receiver."),
    pause: bool = typer.Option(False, "--pause", help="Pause delivery to this destination."),
    resume: bool = typer.Option(False, "--resume", help="Resume delivery to this destination."),
) -> None:
    """Update a destination in the selected project (developer role or above)."""
    if pause and resume:
        raise CLIError("Choose --pause or --resume, not both.")
    changes: dict[str, Any] = {}
    if name is not None:
        changes["name"] = _name(name, "Destination name")
    if url is not None:
        changes["url"] = _webhook_url(url)
    if pause or resume:
        changes["is_active"] = bool(resume)
    if not changes:
        raise CLIError("Specify --name, --url, --pause, or --resume.")
    destination_id = _uuid(destination_id)
    project = _project(ctx)
    data = _request(
        _session(ctx),
        _session(ctx).route(f"/control/v2/projects/{project}/destinations/{destination_id}/"),
        method="PATCH", json_body=changes,
    )
    _result(ctx, "Destination updated", data)


@keys_app.command("list")
def keys_list(ctx: typer.Context) -> None:
    """List API key metadata; the server never returns the raw secret."""
    project = _project(ctx)
    data = _request(_session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/api-keys/"))
    items = _entries(data, "API keys")
    _print_or_table(
        ctx,
        data,
        "API keys",
        ["Name", "Masked key", "Enabled", "Expires", "Key ID"],
        [
            [
                key.get("name"),
                key.get("masked_key"),
                "yes" if key.get("is_active") else "no",
                _date(key.get("expires_at")),
                key.get("id"),
            ]
            for key in items
        ],
    )


@events_app.command("list")
def events_list(
    ctx: typer.Context,
    page: int = typer.Option(1, min=1),
    status_filter: str | None = typer.Option(
        None, "--status", help="delivered, failed, pending, held_for_credits, expired_for_credits..."
    ),
    origin: str | None = typer.Option(
        None, "--origin", help="api, incoming or replay."
    ),
    search: str | None = typer.Option(
        None, "--search", help="Event ID, type or destination."
    ),
) -> None:
    """List recent delivery activity with optional filters."""
    project = _project(ctx)
    params: dict[str, Any] = {"page": page}
    if status_filter:
        params["status"] = status_filter
    if origin:
        params["origin"] = origin
    if search:
        params["q"] = search
    data = _request(
        _session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/events/"), params=params
    )
    items = _entries(data, "events")
    _print_or_table(
        ctx,
        data,
        "Activity",
        ["Created", "Event", "Destination", "Status", "Attempts", "Event ID"],
        [
            [
                _date(x.get("created_at")),
                x.get("event_type"),
                x.get("destination_name"),
                x.get("status"),
                x.get("attempt_count"),
                x.get("id"),
            ]
            for x in items
        ],
        status_column=3,
    )


@events_app.command("export")
def events_export(
    ctx: typer.Context,
    status_filter: str | None = typer.Option(None, "--status"),
    origin: str | None = typer.Option(None, "--origin"),
    event_type: str | None = typer.Option(None, "--type"),
) -> None:
    """Export up to 200 matching events and redacted attempts as JSON."""
    project = _project(ctx)
    params = {"export_type": "json"}
    if status_filter:
        params["status"] = status_filter
    if origin:
        params["origin"] = origin
    if event_type:
        params["event_type"] = event_type
    data = _request(_session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/events/export/"), params=params)
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise CLIError("The API did not return a JSON event export.")
    if data.get("truncated"):
        typer.echo("Export truncated at the server limit. Narrow the filters for a complete export.", err=True)
    _print(ctx, data)


@events_app.command("show")
def events_show(ctx: typer.Context, event_id: str = typer.Argument(...)) -> None:
    """Inspect an event and its delivery attempts (redacted by the API)."""
    project = _project(ctx)
    data = _request(
        _session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/events/{_uuid(event_id)}/")
    )
    if _session(ctx).json_output:
        _print(ctx, data)
        return
    session = _session(ctx)
    session.console.print(
        Panel.fit(
            f"[bold]{_escaped(data.get('event_type'))}[/bold]\n"
            f"Status: {_escaped(str(_colored_status(data.get('status'))))}\n"
            f"Destination: {_escaped(data.get('destination_name'))}\n"
            f"Event ID: {_escaped(data.get('id'))}",
            title="Delivery",
            border_style="cyan",
        )
    )
    if data.get("credit_hold_expires_at"):
        session.console.print("Credit hold deadline:", Text(_safe_terminal_text(data["credit_hold_expires_at"])))
    _table(
        ctx,
        "Delivery attempts",
        ["Attempt", "HTTP", "Duration (ms)", "Time", "Error"],
        [
            [
                x.get("attempt_number"),
                x.get("status_code"),
                x.get("duration_ms"),
                _date(x.get("created_at")),
                x.get("error"),
            ]
            for x in data.get("attempts", [])
        ],
    )


def _delivery_key(session: Session) -> str:
    """Read a project-scoped delivery key without saving or echoing it."""
    env_name = f"HOOKSTRIDE_{session.environment.upper()}_API_KEY"
    token = os.environ.get(env_name, "").strip()
    if not token:
        try:
            # Never fall back to visibly echoed input on a noninteractive terminal.
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                token = getpass.getpass("Project delivery API key (hidden): ").strip()
        except (getpass.GetPassWarning, KeyboardInterrupt, EOFError):
            raise CLIError(
                f"Cannot read a hidden delivery key. Set {env_name} in your shell instead."
            ) from None
    if (
        not token.startswith("whrk_")
        or not 16 <= len(token) <= 512
        or any(ch.isspace() for ch in token)
    ):
        raise CLIError("Expected a valid project delivery API key (whrk_...).")
    return token


@events_app.command("send")
def events_send(
    ctx: typer.Context,
    destination_id: str = typer.Argument(..., help="Existing destination UUID."),
    event_type: str = typer.Option("webhook.test", "--type", help="Event type."),
    payload_file: Path | None = typer.Option(
        None, "--payload-file", help="Optional JSON object file, never passed on the command line."
    ),
    idempotency_key: str | None = typer.Option(None, "--idempotency-key", help="Reuse the same key and data after an uncertain submission."),
    wait: bool = typer.Option(False, "--wait", help="Wait for delivery, failure or credit hold expiry."),
    timeout: int = typer.Option(120, "--timeout", min=5, max=600, help="Maximum wait in seconds."),
) -> None:
    """Send one real event through Hookstride using a project delivery API key."""
    _project(ctx)  # Explicit project selection prevents accidental context-free writes.
    destination_id = _uuid(destination_id)
    event_type = event_type.strip()
    if not event_type or len(event_type) > 160 or any(ord(ch) < 33 or ord(ch) > 126 for ch in event_type):
        raise CLIError("Event type must contain 1–160 visible ASCII characters without spaces.")
    session = _session(ctx)
    payload_limit = PAYLOAD_LIMITS[session.api_version]
    payload: dict[str, Any] = {"message": "Hookstride CLI delivery test", "source": "cli"}
    if payload_file is not None:
        try:
            with payload_file.open("rb") as stream:
                raw = stream.read(payload_limit + 1)
            if len(raw) > payload_limit:
                raise CLIError(f"Payload file exceeds the {payload_limit // 1024} KiB API limit.")
            value = json.loads(raw.decode("utf-8"))
            if not isinstance(value, dict):
                raise CLIError("Payload file must contain a JSON object.")
            # Match HTTPX's compact UTF-8 representation and reject non-finite
            # numeric values / invalid Unicode before making the request.
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
            if len(encoded) > payload_limit:
                raise CLIError(f"JSON payload exceeds the {payload_limit // 1024} KiB API limit.")
        except (OSError, UnicodeError, ValueError, RecursionError):
            raise CLIError("Cannot read payload file as valid JSON.") from None
        payload = value
    if idempotency_key is not None and (
        not idempotency_key or len(idempotency_key) > 255
        or any(ord(ch) < 33 or ord(ch) > 126 for ch in idempotency_key)
    ):
        raise CLIError("Idempotency key must contain 1–255 visible ASCII characters without spaces.")
    submission_key = idempotency_key if idempotency_key is not None else uuid.uuid4().hex
    token = _delivery_key(session)
    retry_hint = (
        f"Retry with --idempotency-key {submission_key} and identical data."
        if idempotency_key is None
        else "Retry with your original --idempotency-key and identical data."
    )
    try:
        data = _request(
            session,
            session.route("/api/v2/events/"),
            method="POST",
            json_body={"endpoint": destination_id, "event_type": event_type, "payload": payload},
            auth_token=token,
            submission_key=submission_key,
        )
        if not _valid_event_result(data, session.api_version):
            raise CLIError("Unexpected event creation response.")
        try:
            event_id = _uuid(data["id"])
        except CLIError:
            raise CLIError("Unexpected event creation response.") from None
    except CLIError as exc:
        raise CLIError(f"{exc} {retry_hint}") from None
    if not session.json_output:
        session.console.print(f"[green]✓[/green] Event accepted: {_escaped(event_id)}")
    hold_statuses = CREDIT_HOLD_STATUSES

    def output_data(*, timed_out: bool = False, poll_failed: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {"id": event_id, "status": data.get("status")}
        if timed_out:
            result["timed_out"] = True
        else:
            result["attempt_count"] = data.get("attempt_count")
        if poll_failed:
            result["poll_failed"] = True
        if poll_failed or timed_out:
            result["accepted"] = True
        if data.get("status") in hold_statuses:
            result["credit_hold_expires_at"] = data.get("credit_hold_expires_at")
        if idempotency_key is None and (
            poll_failed or timed_out or data.get("status") in hold_statuses
        ):
            result["idempotency_key"] = submission_key
        return result

    def fail_wait(reason: str, *, timed_out: bool = False) -> None:
        if session.json_output:
            _print(ctx, output_data(timed_out=timed_out, poll_failed=not timed_out))
        elif idempotency_key is None and data.get("status") not in hold_statuses:
            session.console.print("Idempotency key:", Text(submission_key))
        raise CLIError(
            f"Event {event_id} was accepted. {reason} "
            f"Inspect it with 'events show {event_id}' rather than sending it again. {retry_hint}"
        )

    def describe_hold() -> None:
        session.console.print(
            "Waiting for credits until:" if data.get("status") == "held_for_credits"
            else "Expired without delivery or additional charge at:",
            Text(_safe_terminal_text(data.get("credit_hold_expires_at"))),
        )
        if idempotency_key is None:
            session.console.print("Idempotency key:", Text(submission_key))

    if not session.json_output and data.get("status") in hold_statuses:
        describe_hold()
    if wait and data.get("status") != "expired_for_credits":
        deadline = time.monotonic() + timeout
        previous = None
        while True:
            try:
                polled = _request(session, session.route(f"/api/v2/events/{event_id}/"), auth_token=token)
                if not _valid_event_result(polled, session.api_version) or _uuid(polled["id"]) != event_id:
                    raise CLIError("Unexpected event status response.")
                if data["status"] not in hold_statuses and polled["status"] in hold_statuses:
                    raise CLIError("Unexpected credit hold after funded acceptance.")
                if (
                    data["status"] in hold_statuses and polled["status"] in hold_statuses
                    and _hold_deadline(data.get("credit_hold_expires_at"))
                    != _hold_deadline(polled.get("credit_hold_expires_at"))
                ):
                    raise CLIError("Unexpected change to the credit-hold deadline.")
            except CLIError as exc:
                fail_wait(f"Could not check delivery status. {exc}")
            data = polled
            status = data.get("status")
            if not session.json_output and status != previous:
                session.console.print("  Status:", _colored_status(status))
                previous = status
                if status in hold_statuses:
                    describe_hold()
            if status in {"delivered", "failed", "expired_for_credits"}:
                break
            if time.monotonic() >= deadline:
                fail_wait("The requested wait expired before delivery finished.", timed_out=True)
            time.sleep(min(2, max(0, deadline - time.monotonic())))
    if session.json_output:
        _print(ctx, output_data())
    elif data.get("status") == "delivered":
        session.console.print(f"[green]✓[/green] Delivered: {_escaped(event_id)}")
    elif data.get("status") == "failed":
        safe_error = _safe_terminal_text(data.get("last_error") or "Unknown delivery failure.")
        session.console.print("  Error:", Text(safe_error))
        for attempt in data.get("attempts", []):
            session.console.print(
                f"  Attempt {_escaped(attempt.get('attempt_number', '?'))}: "
                f"HTTP {_escaped(attempt.get('status_code') or 'no response')}"
            )
    if data.get("status") == "expired_for_credits":
        raise CLIError(f"Event {event_id} expired waiting for credits; it was not delivered or charged.")
    if data.get("status") == "failed":
        raise CLIError(f"Event {event_id} failed. Inspect 'events show {event_id}'.")


@billing_app.command("status")
def billing_status(ctx: typer.Context) -> None:
    """Show the selected project's plan and Flex credit balance."""
    project = _project(ctx)
    data = _request(_session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/billing/"))
    if _session(ctx).json_output:
        _print(ctx, data)
        return
    plan = data.get("subscription") or {}
    _session(ctx).console.print(
        Panel.fit(
            f"Plan: [bold]{_escaped(plan.get('plan_code'))}[/bold]\n"
            f"Status: {_escaped(str(_colored_status(plan.get('status'))))}\n"
            f"Flex credits: {_escaped(plan.get('flex_credits'))}\n"
            f"Current period ends: {_escaped(_date(plan.get('current_period_end')))}\n"
            f"Payment attempts: {len(data.get('records', []))}",
            title="Project Billing",
            border_style="cyan",
        )
    )


@billing_app.command("history")
def billing_history(ctx: typer.Context) -> None:
    """View project payment history and payment statuses."""
    project = _project(ctx)
    data = _request(_session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/billing/"))
    records = data.get("records", [])
    _print_or_table(
        ctx,
        records,
        "Payment history",
        ["Date", "Plan", "Amount", "Status", "Reference"],
        [
            [
                _date(r.get("created_at")),
                r.get("plan_code"),
                f"{r.get('currency', '')} {int(r.get('amount_minor', 0)) / 100:.2f}",
                r.get("status"),
                r.get("reference"),
            ]
            for r in records
        ],
        status_column=3,
    )


@incoming_app.command("sources")
def incoming_sources(ctx: typer.Context) -> None:
    """List incoming sources where the feature is available."""
    project = _project(ctx)
    data = _request(_session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/incoming/sources/"))
    items = data.get("sources", [])
    _print_or_table(
        ctx,
        data,
        "Incoming sources",
        ["Name", "Provider", "Routing", "Active", "Source ID"],
        [
            [
                s.get("name"),
                s.get("provider"),
                s.get("routing"),
                "yes" if s.get("is_active") else "no",
                s.get("id"),
            ]
            for s in items
        ],
    )


@incoming_app.command("routes")
def incoming_routes(ctx: typer.Context) -> None:
    """List incoming event-routing rules for the selected project."""
    project = _project(ctx)
    data = _request(_session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/incoming/routes/"))
    routes = data.get("routes", [])
    _print_or_table(
        ctx,
        data,
        "Incoming routes",
        ["Source", "Destination", "Pattern", "Active", "Route ID"],
        [
            [
                route.get("source"),
                route.get("endpoint"),
                route.get("event_pattern"),
                "yes" if route.get("is_active") else "no",
                route.get("id"),
            ]
            for route in routes
        ],
    )


@incoming_app.command("bindings")
def incoming_bindings(ctx: typer.Context) -> None:
    """List existing reference-to-destination bindings."""
    project = _project(ctx)
    data = _request(_session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/incoming/bindings/"))
    bindings = data.get("bindings", [])
    _print_or_table(
        ctx,
        data,
        "Incoming bindings",
        ["Reference", "Source", "Destination", "Binding ID"],
        [
            [
                item.get("reference"),
                item.get("source"),
                item.get("endpoint"),
                item.get("id"),
            ]
            for item in bindings
        ],
    )


@incoming_app.command("registration-keys")
def incoming_registration_keys(ctx: typer.Context) -> None:
    """List masked incoming registration keys (never raw credentials)."""
    project = _project(ctx)
    data = _request(
        _session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/incoming/registration-keys/")
    )
    keys = data.get("keys", [])
    _print_or_table(
        ctx,
        data,
        "Registration keys",
        ["Name", "Masked key", "Active", "Expiry", "Key ID"],
        [
            [
                item.get("name"),
                item.get("masked_key"),
                "yes" if item.get("is_active") else "no",
                _date(item.get("expires_at")),
                item.get("id"),
            ]
            for item in keys
        ],
    )


@app.command("stats")
def delivery_stats(ctx: typer.Context) -> None:
    """Show delivery success/failure totals for the selected project."""
    project = _project(ctx)
    data = _request(_session(ctx), _session(ctx).route(f"/control/v2/projects/{project}/delivery-stats/"))
    if _session(ctx).json_output:
        _print(ctx, data)
        return
    counts = data.get("events", {})
    _table(
        ctx,
        "Delivery overview",
        ["Total", "Delivered", "Failed", "Pending", "Delivered / all"],
        [
            [
                counts.get("total"),
                counts.get("delivered"),
                counts.get("failed"),
                counts.get("pending"),
                f"{counts.get('success_rate', 0)}%",
            ]
        ],
    )
    if "held_for_credits" in counts or "expired_for_credits" in counts:
        _table(
            ctx,
            "Credit continuity (separate from funded deliveries)",
            ["Held for credits", "Expired for credits"],
            [[counts.get("held_for_credits"), counts.get("expired_for_credits")]],
        )
    _session(ctx).console.print(
        "Delivered / all includes pending events. Use 'metrics' for completed "
        "delivery success and current queue health."
    )


@app.command("metrics")
def delivery_metrics(
    ctx: typer.Context,
    days: int = typer.Option(7, "--days", help="Rolling UTC window: 1, 7 or 30 days."),
) -> None:
    """Inspect current queue health and delivery results; not service uptime."""
    if days not in {1, 7, 30}:
        raise CLIError("Choose --days 1, 7 or 30.")
    session = _session(ctx)
    project = _project(ctx)
    data = _request(
        session, session.route(f"/control/v2/projects/{project}/delivery-metrics/"),
        params={"days": days},
    )
    if session.json_output:
        _print(ctx, data)
        return
    events = data.get("events", {})
    queue = data.get("queue", {})
    rate = events.get("terminal_success_rate")
    _table(ctx, f"Delivery results · last {days} days (UTC)",
           ["Delivered", "Failed", "Waiting", "Recovered", "Completed success"],
           [[events.get("delivered"), events.get("failed"), events.get("pending"),
             events.get("recovered_after_retry"), "—" if rate is None else f"{rate}%"]])
    wait = queue.get("oldest_due_wait_seconds")
    _table(ctx, "Current queue · all accepted dates",
           ["Ready", "Scheduled", "In progress", "Longest ready wait"],
           [[queue.get("due_pending"), queue.get("scheduled_pending"),
             queue.get("delivering"), "—" if wait is None else f"{wait}s"]])
    if queue.get("expired_leases", 0):
        session.console.print("Interrupted deliveries are awaiting recovery. Contact Support if delays persist.")
    if queue.get("blocked_credentials", 0):
        session.console.print("Some deliveries are paused because destination credentials are unavailable. Contact Hookstride Support.")
    session.console.print(
        "Completed success excludes waiting events. Queue counts include all dates. "
        "These results are not service uptime or billing usage."
    )


def _action_payload(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as source:
            raw = source.read(10001)
        if len(raw) > 10000:
            raise ValueError("large")
        def reject_constant(_value):
            raise ValueError("Non-finite JSON number")
        data = json.loads(raw, parse_constant=reject_constant)
        if not isinstance(data, dict):
            raise ValueError("object")
        return data
    except (OSError, ValueError, UnicodeError):
        raise CLIError("Use an accessible UTF-8 JSON object file no larger than 10 KB.") from None


def _action_body(ctx: typer.Context, action: str, path: Path) -> dict[str, Any]:
    return {
        "project_id": None if action == "project.create" else _project(ctx),
        "action": action, "payload": _action_payload(path),
    }


@actions_app.command("list")
def actions_list(ctx: typer.Context) -> None:
    """List actions currently permitted for the selected project and user role."""
    data = _request(_session(ctx), _session(ctx).route("/control/v2/support/project-actions/"),
                    params={"project_id": _project(ctx)})
    actions = data.get("available_actions")
    if not isinstance(actions, list):
        raise CLIError("Confirmed actions are not available for this project.")
    _print_or_table(ctx, {"actions": actions}, "Permitted actions", ["Action"], [[a] for a in actions])


@actions_app.command("context")
def actions_context(ctx: typer.Context) -> None:
    """Inspect authorized IDs, current settings, usage and masked metadata for action inputs."""
    data = _request(_session(ctx), _session(ctx).route("/control/v2/support/project-actions/"),
                    params={"project_id": _project(ctx)})
    _print(ctx, data)


@actions_app.command("workspaces")
def actions_workspaces(ctx: typer.Context) -> None:
    """List workspaces where the user may create a project, including the first."""
    data = _request(_session(ctx), _session(ctx).route("/control/v2/support/workspaces/"))
    _print_or_table(ctx, data, "Project creation workspaces", ["ID", "Name", "Role"],
                    [[w.get("id"), w.get("name"), w.get("role")] for w in data.get("workspaces", [])])


@actions_app.command("preview")
def actions_preview(ctx: typer.Context, action: str = typer.Argument(...),
                    input_file: Path = typer.Option(..., "--input-file")) -> None:
    """Read a typed JSON payload and preview an action without performing it."""
    body = _action_body(ctx, action, input_file)
    data = _request(_session(ctx), _session(ctx).route("/control/v2/support/project-actions/preview/"),
                    method="POST", json_body=body)
    _print_or_table(ctx, data, "Review action · no change performed", ["Field", "Value"],
                    [[key, json.dumps(value, ensure_ascii=False)] for key, value in data.get("preview", {}).items()])


@actions_app.command("apply")
def actions_apply(ctx: typer.Context, action: str = typer.Argument(...),
                  input_file: Path = typer.Option(..., "--input-file"),
                  confirm: bool = typer.Option(False, "--confirm", help="Explicitly approve the displayed action without a prompt.")) -> None:
    """Preview, then explicitly confirm one permitted action using a one-use approval."""
    session = _session(ctx)
    body = _action_body(ctx, action, input_file)
    reviewed = _request(session, session.route("/control/v2/support/project-actions/preview/"),
                        method="POST", json_body=body)
    if not isinstance(reviewed.get("approval_id"), str) or not isinstance(reviewed.get("preview"), dict):
        raise CLIError("Could not retrieve a valid action preview. Try again.")
    # JSON scripts require explicit --confirm; never hide a prompt in stdout.
    if session.json_output and not confirm:
        raise CLIError("JSON action execution requires explicit --confirm. Use 'actions preview' first.")
    if not session.json_output:
        _table(ctx, "Review before confirming", ["Field", "Value"],
               [[key, json.dumps(value, ensure_ascii=False)] for key, value in reviewed["preview"].items()])
    if not confirm and not typer.confirm("Apply this action?", default=False):
        session.console.print("Cancelled. No action performed.")
        return
    result = _request(session, session.route("/control/v2/support/project-actions/confirm/"),
                      method="POST", json_body={**body, "approval_id": reviewed["approval_id"]})
    if result.get("success") is not True:
        raise CLIError("The action was not confirmed as completed.")
    outcome = result.get("result", {})
    if session.json_output:
        _print(ctx, outcome)
    else:
        _result(ctx, "Event accepted for delivery" if action.startswith("event.") else "Action completed", outcome, secret=outcome.get("one_time_secret"))


@config_app.command("show")
def config_show(ctx: typer.Context) -> None:
    """View your active environment, project and authentication settings."""
    session = _session(ctx)
    saved = _read_config().get("projects", {})
    selected = session.project or (
        saved.get(session.environment) if isinstance(saved, dict) else None
    )
    from .device_auth import DeviceAuthError, load_credential
    managed = os.environ.get("HOOKSTRIDE_CONTROL_TOKEN", "").startswith("whrctl_")
    try:
        saved_auth = None if managed else load_credential(session)
    except DeviceAuthError as exc:
        raise CLIError(str(exc)) from None
    data = {
        "environment": session.environment,
        "api_url": session.origin,
        "api_version": session.api_version,
        "project": selected,
        "token_configured": bool(managed or (saved_auth and saved_auth.usable)),
        "token_source": "environment" if managed else ("browser" if saved_auth and saved_auth.usable else None),
    }
    if session.json_output:
        _print(ctx, data)
    else:
        _table(
            ctx,
            "Configuration",
            ["Setting", "Value"],
            [[k, v] for k, v in data.items()],
        )


@app.command("listen")
def listen(
    ctx: typer.Context,
    port: int = typer.Argument(..., min=1, max=65535),
    path: str = typer.Option("/", "--path"),
    source: str | None = typer.Option(None, "--source", help="Incoming source UUID."),
    ttl: int = typer.Option(3600, "--ttl", min=60, max=3600, help="Session lifetime in seconds."),
    resume: str | None = typer.Option(None, "--resume", help="Resume an active session UUID."),
) -> None:
    """Forward verified incoming events locally (restricted preview)."""
    from .listen import ListenStopped, local_url, run_listener

    session = _session(ctx)
    if session.json_output:
        raise CLIError("listen uses interactive status output; omit --json.")
    project = _project(ctx)
    token = _token(session)
    try:
        target = local_url(port, path)
        if not source:
            if not sys.stdin.isatty():
                raise CLIError("Choose an incoming source explicitly with --source UUID.")
            data = _request(session, session.route(f"/control/v2/projects/{project}/incoming/sources/"))
            sources = data.get("sources", [])
            _table(ctx, "Select an incoming source", ["ID", "Name", "Provider"], [
                [item["id"], item["name"], item["provider"]]
                for item in sources if item.get("is_active")
            ])
            source = typer.prompt("Source UUID")
        source = _uuid(source)
        run_listener(origin=session.origin, token=token, project_id=project,
                     api_version=session.api_version,
                     source_id=source, target=target, ttl=ttl, resume=_uuid(resume) if resume else None,
                     report=lambda message: session.console.print(_escaped(message)))
    except ListenStopped as exc:
        raise CLIError(str(exc)) from None


def main() -> None:
    try:
        app()
    except CLIError as exc:
        # Error messages are intentionally generic. No auth tokens or response bodies.
        is_json = "--json" in sys.argv[1:]
        if is_json:
            typer.echo(json.dumps({"error": str(exc)}), err=True)
        else:
            Console(stderr=True).print(f"[red]✗[/red] {_escaped(exc)}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
