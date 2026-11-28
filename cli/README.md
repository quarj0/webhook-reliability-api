# Hookstride CLI

Hookstride CLI is the command-line interface for [Hookstride](https://hookstride.com), a hosted webhook delivery and routing platform. Manage projects and destinations, inspect delivery activity, and automate supported workflows from your terminal.

- **Deliver:** send signed events, monitor delivery results, and replay eligible events.
- **Manage:** configure projects, destinations, incoming connections, team access, and alerts through authorized commands.
- **Observe:** inspect delivery attempts, queue health, pipeline readiness, and redacted JSON exports.
- **Develop:** preview verified incoming webhooks on a local HTTP receiver where local forwarding is enabled.
- **Automate:** use structured JSON output and explicit confirmation for supported actions.

Feature availability depends on your account permissions and the connected API. Local forwarding is a restricted preview, not a generally available production feature.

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
hookstride projects create --account ACCOUNT_UUID --name "Staging" --slug staging
hookstride projects update PROJECT_UUID --name "Production EU"

hookstride destinations list
hookstride destinations create --name "Webhook receiver" --url "https://app.example.com/webhooks/hookstride"
hookstride destinations update DESTINATION_UUID --url "https://api.example.com/webhooks/hookstride"
hookstride destinations update DESTINATION_UUID --pause
hookstride destinations update DESTINATION_UUID --resume
hookstride keys list
hookstride events list --status failed
hookstride events show EVENT_UUID
hookstride events send DESTINATION_UUID --type webhook.test --wait
hookstride stats

hookstride incoming sources
hookstride incoming routes
hookstride incoming bindings
hookstride incoming registration-keys

hookstride billing status
hookstride billing history
hookstride config show
```

Replace the example UUIDs with identifiers from your account. Find your workspace's `account_id` with `hookstride --json projects list`; that ID is required for project creation. Project creation and renaming require an admin/owner role. Destination changes require developer access or higher.

Commands that operate on a project use the selected project. You can override the selection for an individual command:

```bash
hookstride --project PROJECT_UUID events list
```

### Interactive console

```bash
hookstride console
```

Use `help` to view commands, Tab for completion, and `exit` or Ctrl+D to leave. The console also supports `show projects`, `show events`, `show destinations`, `use PROJECT_UUID`, `back`, and `set env dev|production`. The same `projects create/update`, `destinations create/update`, and `events send` commands work inside the console. Commands with customer-provided names and URLs are not saved to console history.

### JSON output

Use `--json` before a command to retrieve structured data for scripts:

```bash
hookstride --json projects list
hookstride --project PROJECT_UUID --json events list --status failed
hookstride --env production --json billing history
```

Errors go to standard error; unsuccessful requests return a nonzero exit code. When creating a destination, the server returns a signing secret **once**. Save it securely immediately. Both terminal output and `--json` deliberately include that one-time secret, so avoid piping creation output into logs or public CI artifacts.

### Send a test event

Use an existing active destination from `hookstride destinations list`.
The command securely prompts for a project delivery API key (`whrk_`). It cannot use a
Control API token (`whrctl_`); these credentials have different permissions.

```bash
hookstride --env dev projects use PROJECT_UUID
hookstride --env dev events send DESTINATION_UUID --wait
hookstride --env dev events show EVENT_UUID
```

Use a dedicated test destination that you control. The default event type is `webhook.test`, with the following JSON payload:
`{"message":"Hookstride CLI delivery test","source":"cli"}`.
To send a different JSON object without placing its contents in shell history:

```bash
hookstride --env dev events send DESTINATION_UUID --type demo.delivery --payload-file ./demo-payload.json --wait
```

To avoid the hidden prompt, set `HOOKSTRIDE_PRODUCTION_API_KEY` or
`HOOKSTRIDE_DEV_API_KEY` for the matching environment only.
Never add keys to CLI arguments, commit them to Git, or paste them into a public CI log.
The CLI does not save delivery keys or their prompts in its configuration or history.
The `--wait` flag polls for a terminal status and exits nonzero if delivery fails.
A non-delivered event can be examined using `events show` with the usual Control token.

## Environments and local settings

The CLI connects to the production API by default: `https://api.hookstride.com`.

To inspect the development API explicitly, select it:

```bash
hookstride --env dev console
```

Development requests use `https://api-dev.hookstride.com`. Use a Control API token issued for the selected environment. A custom HTTPS API origin can be supplied with `--api-url`.

Project selections are stored separately by environment in `~/.config/hookstride/settings.json`. This file contains project identifiers, **not authentication tokens**. Console tokens and command history remain in memory and are discarded at exit.

## Documentation

- [Website](https://hookstride.com)
- [Documentation](https://hookstride.com/docs)
- [Service status](https://status.hookstride.com)
- [Support](https://hookstride.com/support)

## Capability boundaries

The CLI supports project/destination creation and updates, event submission and
inspection, incoming configuration inspection, billing history and statistics.
JSON exports and confirmed configuration, replay, team and alert actions are also supported. Use the dashboard for CSV exports, purchasing, credential
management, MFA/ownership controls and Support tickets. Billing output
preserves the actual recorded currency; it does not
convert historical payments into display estimates. `status` checks API and
dependency readiness. Use `status --pipeline` for the
worker-readiness check. Neither mode proves signed delivery or historical uptime.

### Delivery metrics

Inspect the dashboard's queue-health measurements:

```bash
hookstride --project PROJECT_UUID metrics --days 1
hookstride --project PROJECT_UUID --json metrics --days 7
```

Windows are 1, 7 or 30 rolling UTC days. Completed delivery success excludes
waiting events; the current queue includes all accepted dates. `stats` retains
its existing lifetime response and labels its denominator as delivered/all,
including pending events. Neither command measures service uptime or quota usage.
The interactive console supports `metrics --days 7` and `show metrics` too.
This command requires API support for delivery metrics. Select `--env dev` when using a separate development project/token.

### JSON event export

```bash
hookstride --project PROJECT_UUID --json events export --status failed > ./failed-events.json
```

This uses the dashboard's tenant-scoped redaction and export rules, including
recorded attempts. JSON is limited to 200 matching events; the response retains
`truncated` and `limit`, and the CLI reports truncation on stderr. Narrow status,
`--origin` or `--type` filters when needed. CSV remains available in the dashboard.

## Confirmed actions

The CLI supports role-scoped actions with an explicit preview and confirmation flow. List the actions available to your account:

```bash
hookstride --project PROJECT_UUID actions list
hookstride actions workspaces
```

`actions context` shows authorized resource IDs, current settings, remaining
allowance and masked metadata for preparing inputs. It never retrieves raw
API keys or stored signing credentials. The response is scoped to your project
and role; payment history and team details keep their existing permissions.

| Action | Payload fields |
| --- | --- |
| `project.create` | `account_id`, `name`, optional `slug` (no project selection needed) |
| `project.configure` | `name` and/or `slug`, `expected_name`, `expected_slug` |
| `event.test` | `destination_id` |
| `event.replay` | `event_id` (delivered or failed) |
| `binding.create` | `source`, `endpoint`, `reference` |
| `destination.delivery` | `destination_id`, `payload_format`, `field_map`, `expected_payload_format`, `expected_field_map` |
| `team.invite` | `email`, `role` |
| `team.member` | `member_id`, `action` (`role` or `remove`), `expected_role`; `role` for role changes |
| `team.resend` / `team.revoke` | `invite_id`, `expected_email`, `expected_role` |
| `alerts.update` | `enabled`, `expected_enabled` (booleans) |
| `alerts.test` | Empty object |

Expected values come from the current context. Changes between preview and
confirmation are rechecked. Additional destination, source and route actions may be available depending on your permissions and the connected API.

Write a non-secret JSON object to a private local file. For example, a replay
payload contains `{"event_id":"EVENT_UUID"}`. Then review and explicitly apply:

```bash
hookstride --env dev --project PROJECT_UUID actions preview event.replay --input-file ./replay.json
hookstride --env dev --project PROJECT_UUID actions apply event.replay --input-file ./replay.json
```

Apply obtains a fresh five-minute, single-use approval, displays the effect and
asks for confirmation. Scripts must provide `--confirm`; `--json` execution
requires that explicit flag. Cancellation never confirms or dispatches the
operation. First-project creation uses `project.create` with an `account_id`,
`name` and optional `slug` in the file and does not require a selected project.

Supported actions depend on the current role and backend: project setup,
destinations, incoming sources/routes, reference registration, delivery format,
test events/replay, workspace invitations/member access and failure alerts.
Billing and key-management actions are absent. Normal delivery actions still
consume the applicable event units; replay does not imply free processing.
Account permissions, MFA requirements and usage allowances apply. Action payload files and
commands containing them are never retained in console history. Resource
creation can return a one-time signing secret outside chat: save it privately
and do not pipe creation output into logs or public artifacts.

## Local webhook forwarding (restricted preview)

Receive newly verified incoming webhooks on your local HTTP server without exposing it to the internet. Availability depends on your account and connected API.

Select your project and incoming source, then start your HTTP receiver on `127.0.0.1`:

```bash
hookstride projects list
hookstride projects use PROJECT_UUID
hookstride incoming sources
hookstride listen 8000 --path /webhooks --source SOURCE_UUID
```

Use the environment in which your project and source are configured. Developer access or higher is required. Forwarding does not modify existing routes or destinations.

### Event format

The receiver receives a JSON envelope:

```json
{
  "id": "INCOMING_MESSAGE_UUID",
  "source_id": "SOURCE_UUID",
  "type": "example.created",
  "received_at": "2026-11-09T00:00:00+00:00",
  "data": {"example": "value"}
}
```

The `X-Hookstride-Local-Event-Id` and `X-Hookstride-Local-Session-Id` headers identify the event and listener session. The envelope is not the original signed provider request; these headers are identifiers, not authentication credentials.

### Delivery behavior

- The listener forwards new verified events, not historical events.
- A successful HTTP 2xx response acknowledges an event. Other responses and connection errors can cause redelivery.
- Delivery is at least once within session limits; use the stable event ID to deduplicate events before applying side effects.
- Sessions support automatic reconnection, expire after two idle minutes and have a maximum lifetime of one hour.
- Press Ctrl+C to stop the listener. If an interrupted session is still active, resume it with the same token, source, project and receiver:

```bash
hookstride --project PROJECT_UUID listen 8000 --path /webhooks --source SOURCE_UUID --resume SESSION_UUID
```

See the [Hookstride documentation](https://hookstride.com/docs) for additional usage guidance.
