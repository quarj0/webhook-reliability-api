# Hookstride CLI

The official command-line interface for [Hookstride](https://hookstride.com), a webhook delivery service. Use the CLI to manage projects and destinations, send events, inspect delivery attempts, and automate supported account operations.

Hookstride CLI requires a Hookstride account for authenticated commands. It connects to the production API by default. You can check service connectivity without signing in.

## Installation

Requires Python 3.11 or later.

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
```

To upgrade an existing installation, use `uv tool upgrade hookstride-cli` or `pipx upgrade hookstride-cli`. To remove the CLI, use `uv tool uninstall hookstride-cli` or `pipx uninstall hookstride-cli`.

## Getting started

Create a Control API token in your Hookstride dashboard, then open the interactive console:

```bash
hookstride console
```

Run the following commands inside the console:

```text
auth login
show projects
use 1
show destinations
show events
```

Enter your token at the hidden prompt. Use `help` to discover commands, Tab for completion, `auth logout` to clear the console token, and `exit` to close the console. Tokens entered in the console are kept in memory only. The console maintains its own session; signing in there does not authenticate separate terminal commands.

For standalone commands and scripts, provide your Control API token through the `HOOKSTRIDE_CONTROL_TOKEN` environment variable using your shell's secure input or secret manager. For example, in Bash:

```bash
read -rs -p "Control API token: " HOOKSTRIDE_CONTROL_TOKEN
echo
export HOOKSTRIDE_CONTROL_TOKEN
hookstride auth status
hookstride projects list
hookstride projects use PROJECT_UUID
```

A Control API token (`whrctl_`) authorizes account and project management. A project delivery API key (`whrk_`) authorizes event submission. They are not interchangeable. Keep both private.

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

Project creation and updates require an administrator or owner role. Destination changes require developer access or higher. A newly created destination returns its signing secret once; store it securely, including when using JSON output.

## Send and inspect events

Select an active destination you control. Event submission sends a real webhook and uses the project's delivery API key, which the CLI requests at a hidden prompt.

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

Without a payload file, the command sends a sample `webhook.test` event unless you specify another event type. Use `--wait` to follow delivery until success, failure or timeout. Delivery failures return a nonzero exit code. For non-interactive submission to the default API, supply the key through `HOOKSTRIDE_PRODUCTION_API_KEY` using your secret manager.

## Delivery insights and exports

```bash
hookstride stats
hookstride metrics --days 7
hookstride status --pipeline
hookstride --json events export --status failed > failed-events.json
```

- **Stats:** delivery totals, including pending events.
- **Metrics:** completed delivery results for the last 1, 7 or 30 days and current queue health.
- **Status:** API connectivity and readiness; add `--pipeline` to include delivery-worker readiness. These checks do not measure historical uptime.
- **Export:** up to 200 matching events and redacted delivery attempts. Narrow filters if the export is truncated.

## Confirmed actions

Discover the operations available to your account:

```bash
hookstride actions list
hookstride actions context
hookstride actions workspaces
```

Supported operations may include event replay, delivery configuration, workspace invitations, member access and failure alerts. Availability depends on your permissions and account configuration.

To replay an eligible event, create a JSON file named `replay.json` containing its event UUID:

```json
{"event_id": "EVENT_UUID"}
```

```bash
hookstride actions preview event.replay --input-file replay.json
hookstride actions apply event.replay --input-file replay.json
```

The apply command displays a fresh preview and asks for confirmation. For automation, explicitly supply `--confirm`. Replay and other delivery actions consume applicable event units.

## Account information

```bash
hookstride keys list
hookstride billing status
hookstride billing history
hookstride config show
```

API key listings show masked credentials. Billing history retains recorded currencies. Use the dashboard to manage credentials, payments and account security.

## Incoming webhooks and local forwarding

Incoming source, route, binding and registration-key inspection commands require access to incoming webhooks. Run `hookstride incoming --help` for available commands. Local forwarding (`hookstride listen`) is a restricted preview, not a generally available feature of the stable release.

## Scripting and configuration

Place global options before the command:

```bash
hookstride --json projects list
hookstride --project PROJECT_UUID --json events list --status failed
hookstride --no-color destinations list
```

JSON output is designed for automation; unsuccessful commands return a nonzero exit code. Project selection is saved locally, separately for each environment. Control tokens and delivery keys are not written to the settings file.

Run `hookstride --help` for all commands or append `--help` to a command for its options.

## Troubleshooting

- If `hookstride` is not found, ensure the installer’s executable directory is on your PATH and reopen your terminal.
- If authentication fails, confirm that you are using a Control API token for management commands and a project delivery API key for event submission.
- If the API is unavailable, check `hookstride status` and the service status page. Avoid blindly repeating a submission if its outcome is uncertain.
- If a command is denied, check your workspace role, project selection and feature availability.

Never include tokens, signing secrets or private event payloads in a support request.

## Resources

- [Website](https://hookstride.com)
- [Documentation](https://hookstride.com/docs)
- [Service status](https://status.hookstride.com)
- [Support](https://hookstride.com/support)
