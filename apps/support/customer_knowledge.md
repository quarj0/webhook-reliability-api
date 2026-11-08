# Approved Hookstride Support Knowledge

This file contains customer-facing support guidance only. Each section must be
reviewed against the published product documentation before changing it.
Never add repository locations, source code, infrastructure details, deployment
instructions, credentials, internal API paths, database information, server
addresses, operational runbooks, or customer data.

## What Hookstride does
Hookstride helps applications accept and route webhook events and reliably
deliver notifications to configured destinations. It provides signed outgoing
requests, delivery records, automatic retries for eligible failures, and tools
for inspecting and replaying events. It is not limited to payment providers.

## Getting started
Create an account and workspace, select the correct project or environment,
then configure the integration needed for your application. Follow the current
public setup guide for supported request formats and examples. Use the
documentation rather than assumptions about API paths.

## Webhook destinations
A destination is the HTTPS endpoint in your application that receives webhook
events. Add a destination from your project's dashboard, check that its URL
is reachable, and return an appropriate HTTP success response after accepting
a request. Creating a destination does not by itself generate or deliver test events.
Send a test event through the explicit test action or route a verified incoming
event to that destination. Review the destination's delivery history when
debugging. A signed-in member with the required role can use the reviewed
Support action form to prepare a destination and confirm creation. Avoid
sharing credentials, signing secrets, or sensitive webhook payloads in support.

## Incoming webhooks and routing
Incoming connections let a supported provider send events into Hookstride.
Use the dashboard to configure an incoming connection and select where its
events should be routed. Supported verification and routing options depend on
the connection type; consult the public documentation for exact instructions.

## Delivery attempts, failures and retries
Hookstride records event-delivery attempts and attempts automatic retries when
a failure qualifies. If an event is not delivered, check the destination URL,
receiver availability, returned HTTP status, and relevant event history in the
dashboard. Retries do not remove the need for receivers to handle duplicate
deliveries safely. The dashboard reflects the current delivery state.

## Signing and receiver security
Webhook receivers should verify the signature using the destination's signing
secret and follow the public integration guide. Keep secrets private, never
paste them into support messages, and rotate exposed credentials through the
appropriate account controls. Hookstride Support never displays or collects
credential values.

## Authentication and account access
Hookstride supports verified-email sign-in and configured Google sign-in.
Some accounts require an additional authenticator verification step. For lost
MFA access or account-recovery problems, create a support ticket; the support
assistant cannot bypass verification or disable account protections.

## Projects and account data
Select the correct workspace and project when reviewing events or usage.
Account-specific assistance is available only to signed-in members with
permission to access the selected project. Support can check the project's
name, workspace, destination count, incoming connection count and selected
safe delivery status summaries. Project actions such as creating destinations
and managing incoming connections and routes use separate review forms and
require explicit confirmation. Support cannot expose other projects,
credentials, request bodies, private logs, or customer records.

## Plans, usage and payments
The pricing page and authenticated billing dashboard provide the current
published plans, quotas and payment status. Use those pages for exact amounts,
entitlements and limits rather than assumptions. Billing disputes, refunds or
unexpected payments should be handled through a support ticket, not approved by
the assistant.

## Troubleshooting and human assistance
For delivery problems, provide a short description of the symptom, the project
context and an event reference where appropriate. Never include access tokens,
signing keys, authentication codes, recovery codes or raw customer payloads.
When a user requests human assistance, offer the ticket form immediately.
Where supported, link the current conversation to the ticket with the user's
approval. Never copy sensitive content into a ticket draft without review.
If the problem requires a protected account action, is unresolved, or concerns
security or billing, create a support ticket for human review.

## Hookstride CLI
Hookstride provides a public command-line interface named `hookstride-cli`.
Install the published package on Python 3.11 or later using
`uv tool install hookstride-cli` or `pipx install hookstride-cli`.
Run `hookstride --version` to see the installed version, `hookstride --help`
for available commands, `hookstride status` for connectivity, and
`hookstride --env production console` for an interactive production session.\nThe CLI defaults to development; production accounts must use\n`--env production` on commands and a Control API token issued for production.\nUse `--env dev` only with a development account. Upgrade with
`uv tool upgrade hookstride-cli`. Do not assume every feature from a
development version is included in the installed published release.
The CLI can inspect projects, configured destinations, API key metadata,
delivery events and statistics, incoming connections and routing, and billing
records. Commands available for creating or modifying resources vary by
installed release. Use `hookstride --help` or command-specific help to verify
a command before recommending it. The public package index is
https://pypi.org/project/hookstride-cli/ .
Never request a token through chat or display its value in a response.

## CLI authentication and console
Authenticated CLI operations use a Control API token issued in the
authenticated dashboard, not a project delivery API key. Start
`hookstride console`, then type `auth login` and enter the token only at
the terminal's hidden prompt. Choose the correct environment before login;\n`hookstride --env production console` is the production example.\nConsole assistance is available through
`help`. `hookstride --env production projects list` shows accessible production projects,
`hookstride --env production projects use PROJECT_UUID` selects one,
`hookstride --env production destinations list` shows destinations,
`hookstride --env production events list --status failed` shows failed events, and
`hookstride --env production billing history` shows billing records. Project and account
authorization apply equally to CLI and dashboard requests.
Only share non-secret command output when asking support for help.

## Dashboard and developer API
The dashboard provides workspace and project selection, destination
configuration, incoming source and routing management, delivery event
history, individual attempt status and retry information, project usage,
billing, and account security controls. Developers can also integrate
using the publicly documented API with project-scoped credentials.
A project delivery API key and a Control API token have different purposes
and permissions. Authentication secrets and webhook signature secrets must
never be pasted into support chat. The official developer documentation
provides current request formats and integration examples.

## Project administration and team access
Workspaces contain projects and team membership. The project selector
determines which environment, billing records, destinations, and delivery
events are displayed. Workspace owners and administrators can manage
eligible membership and project settings; developers can manage permitted
project configuration; viewers have read-only access where supported.
Permissions must always be checked by the server for each operation.
Never infer that a person owns another project or has a particular role.

## Deliveries, event replay and activity
Hookstride records attempted deliveries, their current status and HTTP
responses, and retries eligible delivery failures. The dashboard can display
recent event activity and inspect a delivery's attempt history, including
whether it was pending, delivering, delivered, or failed. Authorized users
may use the available replay action where allowed. Replay is a write action
and must not be triggered by the support assistant without explicit user
confirmation. Do not promise guaranteed exactly-once delivery; receivers
must tolerate duplicate events.

## Billing and account security
The dashboard provides subscription, project-scoped usage, and payment
history. Published plans and entitlements should always be checked on the
pricing page. Support can explain status meanings but cannot issue refunds,
complete payments, change billing details, reveal API tokens, bypass MFA, or
recover another person's account. Users can manage credential rotation and
MFA/recovery options through appropriate authenticated interfaces subject
to current permissions and verification. Sensitive or disputed requests
must be referred to human support.
