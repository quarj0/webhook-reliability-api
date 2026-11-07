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
Support action form to create, view, rename, update the HTTPS receiving URL,
enable or disable, and delete unused destinations. Every change requires a
preview and explicit confirmation. Destinations with delivery history or
routing dependencies must be disabled instead of deleted. Changes to a URL do
not rotate signing credentials or replay events. Never share credentials,
signing secrets, or sensitive webhook payloads in support.

## Incoming webhooks and routing
Incoming connections let a supported provider send events into Hookstride.
Use the dashboard or the approved Support form to create, view, rename,
enable, disable, and delete unused incoming connections. Connection routing
rules can be created, reviewed, edited, enabled, disabled, or deleted with
explicit confirmation. Reference field paths can be updated for connections
using reference routing. Existing provider signing verification and sensitive
credentials must be managed through their dedicated secure controls, not chat.
Supported verification and routing options depend on the connection type;
consult the public documentation for exact instructions.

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
entitlements and limits rather than assumptions. Billing disputes, refunds, or unexpected payments should be handled through
a reviewable support ticket for human assistance. The assistant cannot issue
refunds, change plans or payment settings, or perform sensitive account actions
such as MFA and API key management.

## Refund requests and verified payments
Hookstride's Billing and Refund Policy is published at /billing-policy.
The standard unused-prepaid-purchase window is 14 calendar days after
successful payment. The charge must belong to the signed-in owner's selected
project and already have a locally reconciled successful status. Failed,
abandoned, pending, unknown and previously refunded payments cannot be
submitted as refund tickets. If the user believes an unsuccessful checkout
actually deducted funds, recommend a billing discrepancy report rather than
a refund ticket. Do not trigger or suggest repeated payment verification calls.

For Team, the prepaid entitlement should be unused since activation; for
Flex, the purchase's granted credits should remain unused. Purchases outside
the standard window, with partial usage or missing historic usage details,
service incidents, incorrectly charged or duplicated payments, and mandatory
legal rights may need individual human review under the policy. Fraud,
chargebacks, account ownership and final eligibility are assessed by staff.
A request can be reviewed without promising a refund.

Ask the authenticated workspace owner to open the billed project, provide
the payment reference from project billing history, select a reason and
submit a reviewable refund ticket. The server checks successful local payment
status, prior refund records and open refund tickets before writing a new
ticket; it never calls Paystack during this check or refunds automatically.
No card information, PINs or authentication secrets are needed.
For exact policy requirements, see /billing-policy.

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
Hookstride provides an official command-line tool, published as `hookstride-cli`.
Install it with `uv tool install hookstride-cli` or
`pipx install hookstride-cli` (Python 3.11 or newer).
Check the installed version with `hookstride --version`, view available
commands with `hookstride --help`, and upgrade with
`uv tool upgrade hookstride-cli`.

The CLI defaults to the development environment. For a production account,
use `hookstride --env production console`, `hookstride --env production status`,
or `hookstride --env production projects list`. Use `--env dev` only with
credentials issued for a development account. CLI capabilities depend on the
installed release: inspecting projects, destinations, key metadata, webhook
events, delivery statistics, incoming routing, usage, and billing is supported.
Some releases can also create or update projects and destinations; check
`hookstride --help` for commands your installed version supports.
The package is available from https://pypi.org/project/hookstride-cli/ .
Do not request authentication credentials through support chat.

## CLI authentication and console
Authenticated CLI operations require a Control API token issued for the
selected environment from the dashboard, not a webhook delivery API key.
Start `hookstride --env production console` for a production account,
then type `auth login` and enter the token in the terminal's private input.
Use `help` for console guidance. One-off production examples include
`hookstride --env production projects list`,
`hookstride --env production destinations list`,
`hookstride --env production events list --status failed`, and
`hookstride --env production billing history`.
Only share non-secret command output when asking support for assistance.
Account and project permissions apply to CLI requests as well.

## Dashboard and developer API
The dashboard supports workspaces, projects, destination configuration,
incoming source and event routing, webhook delivery history, individual
attempts, eligible retries, usage reporting, billing, and account security.
Applications can integrate using the public developer API with project-scoped
credentials. The Control API token and delivery API key are separate
credential types with different permissions. Consult published documentation
for supported request formats and integration examples.

## Project administration and team access
Workspaces contain projects and team memberships. The selected project
determines the environment, destinations, delivery events, and billing data
you are viewing. Owners, administrators, developers, and read-only members
have different permissions depending on the resource. Each action is
authorized by the server; support cannot assume the user's role or grant
access to another project.

## Deliveries, event replay and activity
Webhook event history records the status and attempts of deliveries, including
pending, delivering, delivered, or failed outcomes. Eligible failures can be
retried. Authorized users may replay deliveries where the dashboard offers
the replay action; replay changes account state and requires an explicit
user action or confirmation. Receivers must handle possible duplicate
deliveries safely. Support can explain safe diagnostic summaries but cannot
disclose raw webhook payloads or private system logs.

## Billing and account security
The dashboard shows subscription status, project-scoped usage, payment
records, and eligible security controls such as credential rotation and MFA
management. The pricing and billing pages are the authority for current
entitlements and amounts. Support can explain account features but cannot
issue refunds, complete payments, reveal secrets, bypass MFA, or recover
another user's account. Escalate disputes and protected changes to human
support.
