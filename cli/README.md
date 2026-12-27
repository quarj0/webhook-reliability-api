# Hookstride CLI

Send a webhook, see whether it arrived, and inspect delivery attempts without leaving your terminal. The official [Hookstride](https://hookstride.com) CLI also lets you manage projects and destinations, and preview supported changes before applying them.

CLI 1.3 selects API v2 by default for both production and development. Use an explicit `--api-version` for a compatible origin; `--api-url` changes the origin, not the chosen API version. You can check service readiness without signing in. For commands that access a workspace, you need a Hookstride account and the appropriate credential.

## Installation

Requires Python 3.11 or later. CLI 1.3 supports both API v1 and API v2. Both environments default to v2. If you are using CLI 1.2.0, production defaults to v1; explicitly select v2 for a verified v2 production origin. Check the installed version with hookstride --version. Override the selected version explicitly with `--api-version v1` or `--api-version v2` when your environment supports it. The CLI never switches versions in response to errors and never automatically resubmits an uncertain event.

```bash
uv tool install hookstride-cli
```

Alternatively, install with pipx:

```bash
pipx install hookstride-cli
```

Check your installation and API connectivity:

```bash
hookstride --version
hookstride status
hookstride --env dev --api-version v2 status
```

To upgrade an existing installation to this release, use `uv tool upgrade hookstride-cli` or `pipx upgrade hookstride-cli`. To remove the CLI, use `uv tool uninstall hookstride-cli` or `pipx uninstall hookstride-cli`.

## Getting started

Sign in using your existing browser session and MFA. Choose the workspace you want to authorize:

```bash
hookstride auth login
hookstride auth status
hookstride projects list
hookstride projects use PROJECT_UUID
```

The CLI opens the official verification page and displays a temporary code. Enter the code in the browser; the CLI never asks for your password or MFA code. Use `--no-browser` to open the displayed URL yourself. This requires canonical API v2 and a fresh browser sign-in with verified MFA. The credential is scoped to one workspace and its production-namespace projects, expires after eight hours, and is rechecked against your current role. Account security, team administration and payment actions remain in the dashboard. Run `hookstride auth logout` to revoke the saved CLI session, or revoke it in dashboard Login Sessions.

The interactive console also supports this login:

```text
hookstride console
auth login
show projects
use 1
show destinations
show events
auth logout
```

Local interactive credentials require owner-only POSIX storage. Use managed environment credentials on other systems. Never share the temporary device code displayed by the CLI except on the official verification page.

For automation or legacy compatible deployments, set `HOOKSTRIDE_CONTROL_TOKEN` from a hidden prompt or inject it from your secret manager. For example, in Bash:

```bash
read -rs -p "Control API token: " HOOKSTRIDE_CONTROL_TOKEN
echo
export HOOKSTRIDE_CONTROL_TOKEN
hookstride auth status
hookstride projects list
hookstride projects use PROJECT_UUID
```

Use a **Control API token** (`whrctl_`) for management commands and a **project delivery API key** (`whrk_`) for sending events. They are not interchangeable. Don't put them in command arguments, shell history, logs, or support messages. Run `unset HOOKSTRIDE_CONTROL_TOKEN` when you're done with the terminal session. To enter a legacy management token in the console, explicitly use `auth login --with-token`. A managed token is not revoked by interactive CLI logout.

## Projects and destinations

```bash
hookstride projects list
hookstride projects use PROJECT_UUID
hookstride destinations list
hookstride destinations create --name "Order notifications" --url https://example.com/webhooks
hookstride destinations update DESTINATION_UUID --pause
hookstride destinations update DESTINATION_UUID --resume
```

Select a project by its number in the project list or its full UUID. For workspace project creation, find the workspace account ID with `hookstride --json projects list` or `hookstride actions workspaces`.

```bash
hookstride projects create --account ACCOUNT_UUID --name "My project"
hookstride projects update PROJECT_UUID --name "Order notifications"
```

Project creation and updates require an administrator or owner role. Destination changes require developer access or higher. Copy a new destination's signing secret to a secure store when it is shown. It is returned only once, and that includes JSON output, so don't capture it in shared logs or CI artifacts.

## Send and inspect events

Select a project and an active destination you control. `events send` sends a real webhook, even with the sample payload. The CLI asks for the project's delivery key at a hidden prompt if one is not set.

```bash
hookstride events send DESTINATION_UUID --wait
hookstride events list --status failed
hookstride events show EVENT_UUID
```

To submit your own JSON object, save it in a file:

```json
{"order_id": "12345", "status": "paid"}
```

```bash
hookstride events send DESTINATION_UUID --type order.paid --payload-file order.json --wait
```

Use `--payload-file` for a UTF-8 JSON object up to 64 KiB with API v1 or 256 KiB with API v2. The default event type is `webhook.test`; change it with `--type`. Without `--wait`, an accepted event is not necessarily delivered. With API v2 only, a new HTTP 202 may mean durably held for credits; the receipt includes its expiry. Expired held events are not delivered or charged. The CLI uses an idempotency key on both versions (generating one unless you supply `--idempotency-key`) and negotiates held-event receipts on API v2 only. Retry an uncertain submission only with the same selected API version, origin, idempotency key and unchanged data. In particular, an upgrade never authorizes switching an unresolved v1 submission to v2. HTTP 429 is non-acceptance; the CLI does not automatically retry or fall back to another version. With `--wait`, a failure or timeout returns a nonzero exit code. A timeout doesn't cancel delivery. If an event ID was returned, inspect it with `events show` before sending again.

For non-interactive sends, inject `HOOKSTRIDE_PRODUCTION_API_KEY` from your secret manager. For `--env dev`, use `HOOKSTRIDE_DEV_API_KEY` for that environment. For a v2 development project and a disposable destination you control:

```bash
hookstride --env dev --api-version v2 --project PROJECT_UUID events send DESTINATION_UUID --type order.paid --payload-file order.json --idempotency-key order-12345 --wait
```

## Delivery insights and exports

```bash
hookstride stats
hookstride metrics --days 7
hookstride status --pipeline
hookstride --json events export --status failed > failed-events.json
```

- **Stats:** totals for the selected project, including events still pending.
- **Metrics:** delivery results for a 1-, 7-, or 30-day UTC window, plus the current queue backlog.
- **Status:** service readiness; when v2 is selected, also check canonical v2 health. The v1 status command retains the original public health and readiness checks and does not prove v2 availability. Add `--pipeline` for the existing worker readiness signal, not an end-to-end delivery or uptime guarantee. This isn't a historical uptime report.
- **Export:** up to 200 matching events and their redacted attempts. Narrow your filters if the export is truncated. Treat exported event data as private.

## Confirmed actions

Discover the operations available to your account:

```bash
hookstride actions list
hookstride actions context
hookstride actions workspaces
```

Use `actions list` to see what you can do in the selected project. Available actions depend on your permissions and workspace configuration. `actions context` shows authorized IDs and settings you can use as inputs.

To replay an eligible event, create a JSON file named `replay.json` containing its event UUID:

```json
{"event_id": "EVENT_UUID"}
```

```bash
hookstride actions preview event.replay --input-file replay.json
hookstride actions apply event.replay --input-file replay.json
```

`actions preview` makes no change. In interactive use, `actions apply` fetches a new preview and asks you to confirm. In a script, review the action first, then pass `--confirm` to skip the prompt. Replays use event units when your plan meters them.

## Account information

```bash
hookstride keys list
hookstride billing status
hookstride billing history
hookstride config show
```

API key listings show masked credentials. Billing history retains recorded currencies. Use the dashboard to manage credentials, payments and account security.

## Incoming webhooks and local forwarding

If your project has access to incoming webhooks, use `hookstride incoming --help` to find the source, route, binding and registration-key inspection commands. The CLI does not grant access to those features. In the development dashboard, open Inbound Sources → Local Development, select an active source and copy its listener command. For example:

```bash
hookstride --env dev --project PROJECT_UUID listen 8000 --path /webhooks --source SOURCE_UUID
```

Start a receiver on 127.0.0.1:8000 first. Use test data only. The listener sends a JSON envelope without the provider’s authentication headers. Return a 2xx response to acknowledge it and deduplicate by envelope ID. For Go-managed sources the listener captures newly verified and accepted events on the single development ingress instance. It excludes duplicates, held events and prior history. The bounded queue lives in memory. Restart the listener after an ingress restart or idle expiry. Normal routing and intake charges still apply.

## Scripting and configuration

Place global options before the command:

```bash
hookstride --json projects list
hookstride --project PROJECT_UUID --json events list --status failed
hookstride --no-color destinations list
```

Use `--json` for machine-readable output and check the exit code as well as the response. The CLI saves project selection separately for production and development. `hookstride --json config show` includes the selected API version. A console retains the API version chosen at startup for that environment and switches to the other environment’s default when you run `set env`. It does not write Control API tokens or project delivery keys to the settings file.

Run `hookstride --help` for all commands or append `--help` to a command for its options.

## Troubleshooting

- If `hookstride` is not found, ensure the installer’s executable directory is on your PATH and reopen your terminal.
- If authentication fails, check that the credential matches the command and environment.
- If a command is denied, check the selected project, your workspace role, and whether the feature is enabled.
- If an event is accepted but not delivered, run `hookstride events show EVENT_UUID` to see its attempts. If the API is unavailable, run `hookstride status` or check the service status page.

## Resources

- [Website](https://hookstride.com)
- [CLI documentation](https://hookstride.com/docs#cli-console)
- [Service status](https://status.hookstride.com)
- [Support](https://hookstride.com/support)

If `events send --wait` cannot read the result after acceptance (for example, because the key has only event-write scope), the CLI exits nonzero but retains the accepted event ID and any generated idempotency key. `--json` emits one receipt with `accepted: true` and `poll_failed: true` or `timed_out: true`. Check that event with a read-authorized credential instead of starting a new send.
