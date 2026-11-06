# Hookstride CLI

Hookstride CLI provides secure project and destination management alongside read-only webhook activity, incoming integrations, and billing inspection. It also includes an interactive console.

Version 0.3.0 can create and rename projects, create destinations, and update destination names, HTTPS receiver URLs, and active status. Payment initiation, delivery replay and credential management remain unavailable.

## Installation

Requires Python 3.11 or later.

```bash
uv tool install hookstride-cli
```

Alternatively, use `pipx install hookstride-cli`.

```bash
hookstride --version
hookstride status
hookstride console
```

Upgrade an existing installation with `uv tool upgrade hookstride-cli`.

## Authentication

Authenticated commands require a **Control API token** (`whrctl_`), available from your Hookstride dashboard. Project delivery API keys (`whrk_`) do not grant CLI access.

In an interactive console, run `auth login` and enter the token at the hidden prompt:

```bash
hookstride console
```

For one-off commands, set `HOOKSTRIDE_CONTROL_TOKEN` in your shell without entering it on the command line:

```bash
read -rs "HOOKSTRIDE_CONTROL_TOKEN?Control token: "
echo
export HOOKSTRIDE_CONTROL_TOKEN
hookstride auth status
```

The `read` example above works in **zsh**. In Bash, use `read -rs -p "Control token: " HOOKSTRIDE_CONTROL_TOKEN` followed by `echo` and `export HOOKSTRIDE_CONTROL_TOKEN`.

Tokens entered through `auth login` are retained only for the interactive console session. The CLI does not write tokens to its settings file.

## Commands

```bash
hookstride status
hookstride auth status
hookstride projects list
hookstride projects use PROJECT_UUID
hookstride projects create --account WORKSPACE_UUID --name "Production" --slug production --use
hookstride projects update PROJECT_UUID --name "Production API"

hookstride destinations list
hookstride destinations create --name "Orders" --url https://example.com/hooks --show-secret
hookstride destinations update DESTINATION_UUID --name "Orders v2" --url https://example.com/hooks/v2
hookstride destinations update DESTINATION_UUID --pause
hookstride destinations update DESTINATION_UUID --activate
hookstride keys list
hookstride events list --status failed
hookstride events show EVENT_UUID
hookstride stats

hookstride incoming sources
hookstride incoming routes
hookstride incoming bindings
hookstride incoming registration-keys

hookstride billing status
hookstride billing history
hookstride config show
```

Replace UUID placeholders with IDs from your account. Project creation requires the **workspace/account UUID**, available in `hookstride --json projects list` as `account_id`. Creating/renaming projects requires workspace **admin/owner** privileges; destination writes require **developer** privileges or above. The server enforces these permissions and isolates each project.

Destination creation returns a signing secret only once. Supply `--show-secret` explicitly to reveal it; omit the flag to keep secrets out of terminal and JSON output. Without that flag, rotate the destination secret in the dashboard to obtain a new value. Store it securely and do not commit or share it.

Commands that operate on a project use the selected project. You can override the selection for an individual command:

```bash
hookstride --project PROJECT_UUID events list
```

### Interactive console

```bash
hookstride console
```

Use `help` to view commands, Tab for completion, and `exit` or Ctrl+D to leave. The console supports `show projects`, `show events`, `show destinations`, `use PROJECT_UUID`, `back`, `set env dev|production`, and the same `projects create/update` and `destinations create/update` commands. Only these explicit write actions are accepted; no shell execution or arbitrary API methods are available. Write arguments are never saved to console history.

### JSON output

Use `--json` before a command to retrieve structured data for scripts:

```bash
hookstride --json projects list
hookstride --project PROJECT_UUID --json events list --status failed
hookstride --env production --json billing history
```

Errors go to standard error; unsuccessful requests return a nonzero exit code.

## Environments and local settings

The CLI connects to the production API by default: `https://api.hookstride.com`.
The published CLI package must be updated separately before existing installations receive this change.

To inspect the development API explicitly, select it:

```bash
hookstride --env dev console
```

Development requests use `https://api-dev.hookstride.com`. Use a Control API token issued for the selected environment. A custom HTTPS API origin can be supplied with `--api-url`.

Project selections are stored separately by environment in `~/.config/hookstride/settings.json`. This file contains project identifiers, **not authentication tokens**. Console tokens and command history remain in memory and are discarded at exit.

## Documentation

Documentation: https://hookstride.com
