# Hookstride CLI

Hookstride CLI is a terminal client for the Hookstride Control API. It lets you review projects, webhook deliveries, destinations, incoming integrations, and billing activity without opening the dashboard.

## Install

Requires Python 3.11 or later.

```bash
uv tool install hookstride-cli
```

You can also use `pipx install hookstride-cli`. To upgrade an existing uv installation, run `uv tool upgrade hookstride-cli`.

## Get started

Create a **Control API token** in your Hookstride dashboard. Then open the console:

```bash
hookstride --env production console
```

At the console prompt, enter:

```text
auth login
show projects
use <project-uuid>
show destinations
events list --status failed
show payments
```

`auth login` prompts for your token without displaying it. The token is held in memory for the console session and is not written to your configuration file.

The CLI defaults to the development environment. Use `--env production` when working with your live Hookstride account. Project selection is kept separately for each environment.

## Command-line access

You can also run commands without the interactive console:

```bash
hookstride --env production status
hookstride --env production projects list
hookstride --env production events list --status failed
hookstride --env production billing history
```

Authenticated commands outside the console use the `HOOKSTRIDE_CONTROL_TOKEN` environment variable. Use a Control API token issued for the environment you select.

For JSON output, place `--json` before the command:

```bash
hookstride --env production --json projects list
```

Available commands include project selection, destination and API key listings, incoming source and routing details, delivery events and attempts, delivery statistics, and billing records. Use `hookstride --help` or `help` inside the console to see all options.

## Permissions and local settings

The CLI provides read-only access. It cannot create destinations, rotate keys, replay events, or initiate payments. Access to projects and records is enforced by the Hookstride Control API.

Control API tokens are not saved to disk. The selected project UUID is stored in `~/.config/hookstride/settings.json`.

## Documentation

For API setup and integration guides, visit [Hookstride documentation](https://hookstride.voteeasy.net/docs).
