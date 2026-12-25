# Hookstride CLI

Send a webhook, see whether it arrived, and inspect delivery attempts without leaving your terminal. The official [Hookstride](https://hookstride.com) CLI also lets you manage projects and destinations, and preview supported changes before applying them.

The CLI connects to production by default. You can check service readiness without signing in. For commands that access a workspace, you need a Hookstride account and the appropriate credential.

## Installation

Requires Python 3.11 or later and Hookstride API v2. This major version uses only the v2 API and Control API; it will not fall back to v1. Use the existing v1 client only with a legacy v1 deployment.

```bash
uv tool install 'hookstride-cli>=2,<3'
```

Alternatively, install with pipx:

```bash
pipx install 'hookstride-cli>=2,<3'
```

Check your installation and API connectivity:

```bash
hookstride --version
hookstride status
```

To upgrade an existing installation, use `uv tool upgrade hookstride-cli` or `pipx upgrade hookstride-cli`. To remove the CLI, use `uv tool uninstall hookstride-cli` or `pipx uninstall hookstride-cli`.

## Getting started

Create a Control API token in your Hookstride dashboard after verifying with MFA. Open the interactive console:

```bash
hookstride console
```

Sign in, list your projects, and select one. Replace `1` with the number of the project you want:

```text
auth login
show projects
use 1
show destinations
show events
```

Enter your token at the hidden prompt when you run `auth login`. Use `help` to see available commands and Tab for suggestions. Run `auth logout` to clear the console token or `exit` to leave. The console keeps its token in memory. It does not sign in separate terminal commands.

For standalone commands, set `HOOKSTRIDE_CONTROL_TOKEN` from a hidden prompt or inject it from your secret manager. For example, in Bash:

```bash
read -rs -p "Control API token: " HOOKSTRIDE_CONTROL_TOKEN
echo
export HOOKSTRIDE_CONTROL_TOKEN
hookstride auth status
hookstride projects list
hookstride projects use PROJECT_UUID
```

Use a **Control API token** (`whrctl_`) for management commands and a **project delivery API key** (`whrk_`) for sending events. They are not interchangeable. Don't put them in command arguments, shell history, logs, or support messages. Run `unset HOOKSTRIDE_CONTROL_TOKEN` when you're done with the terminal session.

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

Use `--payload-file` for a UTF-8 JSON object up to 256 KiB. The default event type is `webhook.test`; change it with `--type`. Without `--wait`, an accepted event is queued or durably held for credits, not necessarily delivered. A held receipt includes its expiry; replenish credits before that deadline. Expired held events are not delivered or charged. The CLI negotiates the held-event contract and creates a unique idempotency key unless you supply `--idempotency-key`. Retry an uncertain submission with the same key and unchanged data; HTTP 429 is non-acceptance. With `--wait`, a failure or timeout returns a nonzero exit code. A timeout doesn't cancel delivery. If an event ID was returned, inspect it with `events show` before sending again.

For non-interactive sends, inject `HOOKSTRIDE_PRODUCTION_API_KEY` from your secret manager. For `--env dev`, use `HOOKSTRIDE_DEV_API_KEY` for that environment.

## Delivery insights and exports

```bash
hookstride stats
hookstride metrics --days 7
hookstride status --pipeline
hookstride --json events export --status failed > failed-events.json
```

- **Stats:** totals for the selected project, including events still pending.
- **Metrics:** delivery results for a 1-, 7-, or 30-day UTC window, plus the current queue backlog.
- **Status:** control-plane readiness and canonical v2 API health; add `--pipeline` to include delivery-worker readiness. An older API version is not reported as online. This isn't a historical uptime report.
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

If your project has access to incoming webhooks, use `hookstride incoming --help` to find the source, route, binding and registration-key inspection commands. The CLI does not grant access to those features. Local forwarding with `hookstride listen` is a restricted preview, not a generally available feature.

## Scripting and configuration

Place global options before the command:

```bash
hookstride --json projects list
hookstride --project PROJECT_UUID --json events list --status failed
hookstride --no-color destinations list
```

Use `--json` for machine-readable output and check the exit code as well as the response. The CLI saves project selection separately for production and development. It does not write Control API tokens or project delivery keys to the settings file.

Run `hookstride --help` for all commands or append `--help` to a command for its options.

## Troubleshooting

- If `hookstride` is not found, ensure the installer’s executable directory is on your PATH and reopen your terminal.
- If authentication fails, check that the credential matches the command and environment.
- If a command is denied, check the selected project, your workspace role, and whether the feature is enabled.
- If an event is accepted but not delivered, run `hookstride events show EVENT_UUID` to see its attempts. If the API is unavailable, run `hookstride status` or check the service status page.

## Resources

- [Website](https://hookstride.com)
- [CLI documentation](https://hookstride.com/docs/cli)
- [Service status](https://status.hookstride.com)
- [Support](https://hookstride.com/support)

If `events send --wait` cannot read the result after acceptance (for example, because the key has only event-write scope), the CLI exits nonzero but retains the accepted event ID and any generated idempotency key. `--json` emits one receipt with `accepted: true` and `poll_failed: true` or `timed_out: true`. Check that event with a read-authorized credential instead of starting a new send.
