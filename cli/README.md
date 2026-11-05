# Hookstride CLI

Hookstride CLI provides command-line access to project details, webhook delivery activity, and billing records through the Hookstride Control API. Use individual commands or the interactive console to inspect your account without opening the dashboard.

## Installation

Requires Python 3.11 or later.

```bash
uv tool install hookstride-cli
```

Alternatively, use `pipx install hookstride-cli`. Upgrade an existing installation with `uv tool upgrade hookstride-cli`.

Confirm the installation:

```bash
hookstride --version
hookstride status
```

## Interactive console

Start the console:

```bash
hookstride console
```

The console opens against the development API. Enter `help` to list commands; Tab completes recognized commands. Use `exit` or Ctrl+D to close it.

```text
hookstride [dev] > auth login
Control token (hidden):
hookstride [dev] > show projects
hookstride [dev] > show destinations
hookstride [dev] > events list --status failed
hookstride [dev] > show payments
```

Select a project with `use UUID` after listing projects. The console also supports `set env production`, `set env dev`, `show options`, `back`, and `json` before supported commands.

## Authentication

Create a **Control API management token** in your Hookstride dashboard. These tokens start with `whrctl_` and require MFA verification when issued. Webhook delivery API keys (`whrk_`) cannot authenticate the CLI.

For the interactive console, run `auth login`. The token is entered through a hidden prompt and retained only for that console session.

For individual commands, set `HOOKSTRIDE_CONTROL_TOKEN` in your shell. On Bash or Zsh, you can enter it without adding the value to shell history:

```bash
read -rsp "Control API token: " HOOKSTRIDE_CONTROL_TOKEN
printf '\n'
export HOOKSTRIDE_CONTROL_TOKEN
hookstride auth status
```

Remove it from your shell with `unset HOOKSTRIDE_CONTROL_TOKEN`. Environment variables may be accessible to other processes with sufficient privileges; use short-lived tokens.

## Commands

The CLI supports these inspection commands:

| Area | Commands |
| --- | --- |
| Account | `auth status`, `config show` |
| Projects | `projects list`, `projects use UUID` |
| Destinations and keys | `destinations list`, `keys list` |
| Webhooks | `events list`, `events show UUID`, `stats` |
| Incoming integrations | `incoming sources`, `incoming routes`, `incoming bindings`, `incoming registration-keys` |
| Billing | `billing status`, `billing history` |

For example, select a project and inspect failed deliveries:

```bash
hookstride projects list
hookstride projects use YOUR_PROJECT_UUID
hookstride events list --status failed
hookstride stats
```

`projects use` remembers the project for the selected environment. Add `--project YOUR_PROJECT_UUID` before a command to override that selection without changing the saved preference.

### JSON output

Add `--json` before the command to receive the complete structured API response:

```bash
hookstride --json projects list
hookstride --json events list --status failed
hookstride --env production --json billing history
```

Tabular output may shorten long identifiers to fit the terminal; JSON output preserves the original values.

## Development and production

The CLI uses the development environment by default:

- Development: `https://api-dev.hookstride.voteeasy.net`
- Production: `https://api.hookstride.voteeasy.net`

Specify production explicitly:

```bash
hookstride --env production console
hookstride --env production status
```

Use a separate management token for each environment. When switching environments inside the console, authenticate again with `auth login`. You can also set `HOOKSTRIDE_DEV_CONTROL_TOKEN` and `HOOKSTRIDE_PRODUCTION_CONTROL_TOKEN` for their respective environments. A generic `HOOKSTRIDE_CONTROL_TOKEN` is not carried across a console environment switch.

For self-hosted or local testing, supply an origin with `--api-url`; HTTPS is required except for loopback HTTP.

## Security and limitations

API operations in this release are read-only. The CLI can inspect project resources, events, and billing, but cannot create destinations, send or replay events, rotate credentials, or initiate payments.

The CLI saves only the selected project UUID for each environment in `~/.config/hookstride/settings.json`. It does not save management tokens. Interactive command history is held in memory, with sensitive input excluded.

For command options, run `hookstride --help` or `help` in the console.
