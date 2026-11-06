"""Hookstride CLI: project-scoped Control API inspection and management.

Management commands use control tokens; this module never persists a token.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import unicodedata
import uuid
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
ORIGINS = {
    "dev": "https://api-dev.hookstride.com",
    "production": "https://api.hookstride.com",
}
app = typer.Typer(
    help="Hookstride · manage projects and destinations, inspect deliveries.",
    add_completion=False,
    no_args_is_help=False,
    pretty_exceptions_show_locals=False,
)
auth_app = typer.Typer(help="Check Control API authentication.")
projects_app = typer.Typer(help="List, create, rename and select workspace projects.")
destinations_app = typer.Typer(help="List, create and update webhook destinations.")
events_app = typer.Typer(help="Inspect delivery history and attempts.")
billing_app = typer.Typer(help="Inspect project-isolated billing.")
incoming_app = typer.Typer(help="Inspect incoming webhook sources.")
keys_app = typer.Typer(help="Inspect masked project API keys.")
config_app = typer.Typer(help="Inspect local CLI configuration.")
app.add_typer(auth_app, name="auth")
app.add_typer(projects_app, name="projects")
app.add_typer(destinations_app, name="destinations")
app.add_typer(events_app, name="events")
app.add_typer(billing_app, name="billing")
app.add_typer(incoming_app, name="incoming")
app.add_typer(keys_app, name="keys")
app.add_typer(config_app, name="config")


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
    ) -> None:
        if environment not in ORIGINS:
            raise CLIError("Choose --env dev or --env production.")
        self.environment = environment
        self.origin = _origin(api_url or ORIGINS[environment])
        self.project = _uuid(project) if project else None
        self.json_output = json_output
        self.console = Console(
            stderr=False,
            no_color=no_color or json_output,
            force_terminal=False if json_output else None,
        )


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
        raise CLIError("Expected a valid project or event UUID.") from exc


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


def _token() -> str:
    token = os.environ.get("HOOKSTRIDE_CONTROL_TOKEN", "").strip()
    if not token.startswith("whrctl_"):
        raise CLIError(
            "Control token missing. Set HOOKSTRIDE_CONTROL_TOKEN to an MFA-verified "
            "management token from the Hookstride dashboard."
        )
    return token


def _request(
    session: Session,
    path: str,
    *,
    authenticate: bool = True,
    params: dict[str, Any] | None = None,
    method: str = "GET",
    body: dict[str, Any] | None = None,
) -> Any:
    headers = {"Accept": "application/json"}
    if authenticate:
        headers["Authorization"] = "Bearer " + _token()
    try:
        with httpx.Client(
            base_url=session.origin,
            headers=headers,
            timeout=15,
            follow_redirects=False,
        ) as client:
            # This API client accepts only known methods; never follow redirects
            # or put tokens/fields in query strings for write operations.
            if method not in {"GET", "POST", "PATCH"}:
                raise CLIError("Unsupported request method.")
            response = client.request(method, path, params=params, json=body)
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        # Never print provider errors: transport exceptions may include headers.
        raise CLIError(
            "Unable to reach the Hookstride API. Check the URL and connection."
        ) from None
    if response.status_code == 401:
        raise CLIError(
            "Authentication rejected. Check that your control token is valid."
        )
    if response.status_code == 403:
        raise CLIError("Access denied for this account or project (HTTP 403).")
    if response.status_code == 404:
        raise CLIError("Resource not found or not enabled for this project (HTTP 404).")
    if response.status_code in {400, 409, 422}:
        raise CLIError(f"Request validation failed (HTTP {response.status_code}). Check the field values.")
    if not 200 <= response.status_code < 300:
        raise CLIError(f"API request failed (HTTP {response.status_code}).")
    try:
        return response.json()
    except ValueError as exc:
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
    }.get(label.lower(), "white")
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
    """Start the interactive read-only Hookstride operator console."""
    from .console import run_console

    run_console(_session(ctx))


@app.callback(invoke_without_command=True)
def root(
    ctx: typer.Context,
    env: str = typer.Option("production", "--env", help="production (default) or dev."),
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
        ctx.obj = Session(env, api_url, project, json_output, no_color)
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


@app.command("status")
def status(ctx: typer.Context) -> None:
    """Check whether Hookstride is online."""
    session = _session(ctx)
    try:
        checks = {
            label: _request(session, f"/{label}/", authenticate=False)
            for label in ("health", "ready")
        }
        health = checks["health"]
        readiness = checks["ready"]
        online = (
            isinstance(health, dict)
            and health.get("status") in {"ok", "healthy"}
            and isinstance(readiness, dict)
            and readiness.get("status") == "ready"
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


@auth_app.command("status")
def auth_status(ctx: typer.Context) -> None:
    """Verify your Control API token without printing it."""
    data = _request(_session(ctx), "/control/v1/me/")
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


@projects_app.command("list")
def projects_list(ctx: typer.Context) -> None:
    """List projects accessible to the signed-in account."""
    data = _request(_session(ctx), "/control/v1/projects/")
    items = _entries(data, "projects")
    _print_or_table(
        ctx,
        data,
        "Projects",
        ["Name", "Workspace", "Role", "Plan", "Project ID"],
        [
            [
                p.get("name"),
                p.get("account_name"),
                p.get("role"),
                (p.get("subscription") or {}).get("plan_code"),
                p.get("id"),
            ]
            for p in items
        ],
    )


@projects_app.command("use")
def projects_use(
    ctx: typer.Context, project_id: str = typer.Argument(..., help="Project UUID.")
) -> None:
    """Choose a default project for this environment (only saves its UUID)."""
    session = _session(ctx)
    project_id = _uuid(project_id)
    data = _request(session, f"/control/v1/projects/{project_id}/")
    _save_project(session.environment, project_id)
    if session.json_output:
        _print(ctx, {"selected_project": project_id, "name": data.get("name")})
    else:
        session.console.print(
            f"[green]✓[/green] Using [bold]{_escaped(data.get('name'))}[/bold] "
            f"({project_id}) in {session.environment}."
        )


def _required_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 120:
        raise CLIError("Name must contain 1–120 non-whitespace characters.")
    return cleaned


def _destination_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        # Backend applies the complete public-target and SSRF validation.
        valid = (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and not parsed.username
            and not parsed.password
            and not parsed.fragment
            and len(value) <= 500
        )
    except ValueError:
        valid = False
    if not valid:
        raise CLIError("Destination URL must be a valid HTTPS address (max 500 characters).")
    return value


@projects_app.command("create")
def projects_create(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name", help="Project display name."),
    account: str = typer.Option(..., "--account", help="Workspace/account UUID."),
    slug: str | None = typer.Option(None, "--slug", help="Optional project slug."),
    use: bool = typer.Option(False, "--use", help="Select the new project locally."),
) -> None:
    """Create a project in a workspace where you are an admin or owner."""
    session = _session(ctx)
    payload: dict[str, Any] = {"name": _required_name(name), "account_id": _uuid(account)}
    if slug is not None:
        payload["slug"] = slug
    result = _request(session, "/control/v1/projects/", method="POST", body=payload)
    if not isinstance(result, dict) or not result.get("id"):
        raise CLIError("API returned an unexpected project response.")
    if use:
        _save_project(session.environment, _uuid(result["id"]))
    if session.json_output:
        _print(ctx, result)
    else:
        session.console.print(
            f"[green]✓[/green] Created project [bold]{_escaped(result.get('name'))}[/bold] "
            f"({_escaped(result['id'])})."
        )
        if use:
            session.console.print("[dim]Selected this project for the current environment.[/dim]")


@projects_app.command("update")
def projects_update(
    ctx: typer.Context,
    project_id: str = typer.Argument(..., help="Project UUID to rename."),
    name: str = typer.Option(..., "--name", help="New display name."),
) -> None:
    """Rename a project; its slug, workspace and billing remain unchanged."""
    project_id = _uuid(project_id)
    result = _request(
        _session(ctx), f"/control/v1/projects/{project_id}/",
        method="PATCH", body={"name": _required_name(name)},
    )
    if _session(ctx).json_output:
        _print(ctx, result)
    else:
        _session(ctx).console.print(
            f"[green]✓[/green] Renamed project to [bold]{_escaped(result.get('name'))}[/bold]."
        )


@destinations_app.command("create")
def destinations_create(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name", help="Destination display name."),
    url: str = typer.Option(..., "--url", help="HTTPS webhook receiver URL."),
    show_secret: bool = typer.Option(
        False, "--show-secret", help="Reveal the one-time signing secret in output."
    ),
) -> None:
    """Create a destination in the selected project."""
    project = _project(ctx)
    result = _request(
        _session(ctx), f"/control/v1/projects/{project}/destinations/",
        method="POST", body={"name": _required_name(name), "url": _destination_url(url)},
    )
    if not isinstance(result, dict) or not isinstance(result.get("destination"), dict):
        raise CLIError("API returned an unexpected destination response.")
    safe = {"destination": result["destination"]}
    if show_secret:
        safe["signing_secret"] = result.get("signing_secret")
    if _session(ctx).json_output:
        _print(ctx, safe)
    else:
        destination = safe["destination"]
        _session(ctx).console.print(
            f"[green]✓[/green] Created destination "
            f"[bold]{_escaped(destination.get('name'))}[/bold] "
            f"({_escaped(destination.get('id'))})."
        )
        if show_secret:
            _session(ctx).console.print(
                "[yellow]Save the signing secret securely; this is its only display.[/yellow]"
            )
            _session(ctx).console.print(_plain(result.get("signing_secret")))
        else:
            _session(ctx).console.print(
                "[yellow]Signing secret was hidden. Rotate it in the dashboard if needed. "
                "Use --show-secret at creation to reveal it once.[/yellow]"
            )


@destinations_app.command("update")
def destinations_update(
    ctx: typer.Context,
    destination_id: str = typer.Argument(..., help="Destination UUID."),
    name: str | None = typer.Option(None, "--name", help="New name."),
    url: str | None = typer.Option(None, "--url", help="New HTTPS receiver."),
    activate: bool = typer.Option(False, "--activate", help="Resume delivery."),
    pause: bool = typer.Option(False, "--pause", help="Pause delivery."),
) -> None:
    """Update a destination's name, receiver URL, or active state."""
    if activate and pause:
        raise CLIError("Choose either --activate or --pause, not both.")
    data: dict[str, Any] = {}
    if name is not None:
        data["name"] = _required_name(name)
    if url is not None:
        data["url"] = _destination_url(url)
    if activate:
        data["is_active"] = True
    if pause:
        data["is_active"] = False
    if not data:
        raise CLIError("Specify --name, --url, --activate, or --pause.")
    project = _project(ctx)
    destination_id = _uuid(destination_id)
    result = _request(
        _session(ctx), f"/control/v1/projects/{project}/destinations/{destination_id}/",
        method="PATCH", body=data,
    )
    if _session(ctx).json_output:
        _print(ctx, result)
    else:
        _session(ctx).console.print(
            f"[green]✓[/green] Updated destination "
            f"[bold]{_escaped(result.get('name'))}[/bold] "
            f"({_escaped(destination_id)})."
        )


@destinations_app.command("list")
def destinations_list(ctx: typer.Context, page: int = typer.Option(1, min=1)) -> None:
    """List the selected project's outgoing destinations."""
    project = _project(ctx)
    data = _request(
        _session(ctx),
        f"/control/v1/projects/{project}/destinations/",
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


@keys_app.command("list")
def keys_list(ctx: typer.Context) -> None:
    """List API key metadata; the server never returns the raw secret."""
    project = _project(ctx)
    data = _request(_session(ctx), f"/control/v1/projects/{project}/api-keys/")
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
        None, "--status", help="delivered, failed, pending..."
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
        _session(ctx), f"/control/v1/projects/{project}/events/", params=params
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


@events_app.command("show")
def events_show(ctx: typer.Context, event_id: str = typer.Argument(...)) -> None:
    """Inspect an event and its delivery attempts (redacted by the API)."""
    project = _project(ctx)
    data = _request(
        _session(ctx), f"/control/v1/projects/{project}/events/{_uuid(event_id)}/"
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


@billing_app.command("status")
def billing_status(ctx: typer.Context) -> None:
    """Show the selected project's plan and Flex credit balance."""
    project = _project(ctx)
    data = _request(_session(ctx), f"/control/v1/projects/{project}/billing/")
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
    """Display per-project Paystack payment attempts and their statuses."""
    project = _project(ctx)
    data = _request(_session(ctx), f"/control/v1/projects/{project}/billing/")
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
    """List configured incoming sources, when ingress is enabled."""
    project = _project(ctx)
    data = _request(_session(ctx), f"/control/v1/projects/{project}/incoming/sources/")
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
    data = _request(_session(ctx), f"/control/v1/projects/{project}/incoming/routes/")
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
    data = _request(_session(ctx), f"/control/v1/projects/{project}/incoming/bindings/")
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
        _session(ctx), f"/control/v1/projects/{project}/incoming/registration-keys/"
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
    data = _request(_session(ctx), f"/control/v1/projects/{project}/delivery-stats/")
    if _session(ctx).json_output:
        _print(ctx, data)
        return
    counts = data.get("events", {})
    _table(
        ctx,
        "Delivery overview",
        ["Total", "Delivered", "Failed", "Pending", "Success"],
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


@config_app.command("show")
def config_show(ctx: typer.Context) -> None:
    """Print the active API/profile settings, never the token value."""
    session = _session(ctx)
    saved = _read_config().get("projects", {})
    selected = session.project or (
        saved.get(session.environment) if isinstance(saved, dict) else None
    )
    data = {
        "environment": session.environment,
        "api_url": session.origin,
        "project": selected,
        "token_configured": bool(
            os.environ.get("HOOKSTRIDE_CONTROL_TOKEN", "").startswith("whrctl_")
        ),
        "token_source": (
            "environment"
            if os.environ.get("HOOKSTRIDE_CONTROL_TOKEN", "").startswith("whrctl_")
            else None
        ),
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


def main() -> None:
    try:
        app()
    except CLIError as exc:
        # Error messages are intentionally generic. No auth tokens or response bodies.
        is_json = "--json" in sys.argv[1:]
        if is_json:
            typer.echo(json.dumps({"error": str(exc)}), err=True)
        else:
            Console(stderr=True).print(f"[red]✗[/red] {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
