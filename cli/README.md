# Hookstride CLI (preview)

A fast, colorful, read-only terminal for the Hookstride Control API. Inspired by the clarity of tools like Nmap, it keeps ordinary REST responses unchanged for apps and integrations.

## Install

From the Hookstride repository root:

```bash
uv tool install ./cli
hookstride --version
hookstride --help
```

Or with pipx: `pipx install ./cli`.

Requires Python 3.11 or newer. Installing the CLI does not install or run the Django backend.

## Authentication

In the Hookstride dashboard, generate an MFA-verified **Control API / Management token**, beginning with `whrctl_`. Do **not** use a `whrk_` delivery API key, and never paste a token directly into commands or issue comments.

The CLI reads `HOOKSTRIDE_CONTROL_TOKEN` from your current shell; it **does not persist tokens** on disk. For a Bash/Zsh terminal, paste interactively without writing the token in your command history:

```bash
printf "Control token: "
read -rs HOOKSTRIDE_CONTROL_TOKEN
printf "\\n"
export HOOKSTRIDE_CONTROL_TOKEN

hookstride auth status
```

The token may remain in your shell environment until you run `unset HOOKSTRIDE_CONTROL_TOKEN`. Environment values may be inspectable by processes with the appropriate local privileges; use an ephemeral, limited-life management token. Avoid recording terminal sessions while entering secrets.

## Explore development

```bash
hookstride status
hookstride auth status
hookstride projects list
hookstride projects use 00000000-0000-0000-0000-000000000000

hookstride destinations list
hookstride keys list
hookstride incoming sources
hookstride incoming routes
hookstride incoming bindings
hookstride incoming registration-keys
hookstride events list --status failed
hookstride events show 00000000-0000-0000-0000-000000000000
hookstride stats
hookstride billing status
hookstride billing history
hookstride config show
```

Replace the sample UUIDs with your own project/event IDs.

The CLI starts on `https://api-dev.hookstride.voteeasy.net`. Use `--env production` (before the command) to target `https://hookstride.voteeasy.net`; configure each environment with its own corresponding Control token. You can also use `--api-url https://your-api-host` for a custom origin, or HTTP on loopback for local testing.

**Project selection is environment-specific.** The only persisted data is a project UUID in `~/.config/hookstride/settings.json`, owner-readable; not your credentials. Override temporarily with `--project PROJECT_UUID`.

## Development checks

When the GitHub Actions runner is unavailable, run the **same** CLI tests locally
without sending anything to the live Hookstride API:

```bash
bash cli/scripts/check.sh
```

This checks Python syntax, Ruff, isolated unit tests using mocked HTTP responses,
and basic commands. A successful local run is not a substitute for a live
read-only smoke test against the deployed development API.

Tables use compact, borderless columns. Identifiers and long URLs are shortened
only when necessary to fit the terminal; the actual API response is not changed.
Use `--json` to copy complete project IDs, payment references and destination URLs.

## Output for scripts

Pass `--json` **before** the command:

```bash
hookstride --json projects list | jq .
hookstride --json events list --status failed | jq '.results'
hookstride --env production --json billing history
```

The raw structured response is printed to stdout without terminal formatting. Network and HTTP errors go to stderr and cause a nonzero exit status.

## Scope

Version 0.1 includes project, destination, incoming-source, delivery-stat, activity and billing **reads**. It does not yet create destinations, emit events, replay events, rotate credentials, or trigger payments. Those workflows require additional confirmation and integration tests before exposing them in a CLI. Server-side authorization, project scoping, and response redaction remain enforced by the Control API.

Do not store passwords, signing secrets, private keys, or Paystack keys in Hookstride CLI configuration.
