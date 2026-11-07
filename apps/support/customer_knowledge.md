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

## Command-line interface (CLI)
Hookstride provides an official command-line tool called Hookstride CLI. Install
it using `uv tool install hookstride-cli` (Python 3.11 or newer), or use
`pipx install hookstride-cli`. Check your version with `hookstride --version`,
test connectivity with `hookstride status`, and start the interactive terminal
with `hookstride console`. Type `help` in the console to see available commands.
To inspect authorized account data, sign in with a Control API token obtained
from the dashboard; do not share tokens in support chat. The CLI can inspect
projects, destinations, events, incoming connections, usage and billing
information. For example, `hookstride projects list`,
`hookstride destinations list`, `hookstride events list --status failed`,
and `hookstride incoming sources` are available. This published CLI currently
does not create or modify account resources. Select production explicitly with
`hookstride --env production console`; otherwise its default API is development.
Use `hookstride --help` for current command options.
