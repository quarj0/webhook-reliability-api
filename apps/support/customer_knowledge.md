# Approved Hookstride Support Knowledge

This file contains customer-facing support guidance only. Each section must be
reviewed against the published product documentation before changing it.
Never add repository locations, source code, infrastructure details, deployment
instructions, credentials, internal API paths, database information, server
addresses, operational runbooks, or customer data.

## What Hookstride does
Hookstride is a provider-neutral service for reliable, asynchronous HTTP webhook
delivery. Applications submit events to project destinations through an
authenticated outgoing API, or connect supported incoming senders. Hookstride signs outbound requests, records
delivery attempts, retries eligible failures, provides replay and searchable
activity, and supports outbound fan-out and incoming event routing. The API,
CLI and dashboard provide complementary ways to work with projects and
deliveries. Hookstride transports events: it does not itself send SMS, push
notifications or emails, process payments, or execute customer business logic.
Receivers must handle possible duplicate deliveries.

## Hookstride capabilities and workflows
Hookstride supports outgoing signed webhook delivery and incoming verification
for Stripe, Paystack, GitHub and custom HMAC senders. Outgoing events have automatic retries for eligible
failures, idempotent ingestion, searchable logs, delivery attempts and replay.
Incoming routes support event-type patterns, exact field matching, trusted
references and one-to-many delivery. An outbound fan-out API supports sending
one business event to several destinations. Supported delivery formats include
the standard envelope, raw JSON and bounded field mapping. The dashboard,
API and CLI provide project, destination and delivery-management workflows.
Free, Team and Flex offer free or prepaid usage without automatic overage
billing. Explain Hookstride's actual features and plan limitations clearly.
Keep product descriptions focused on Hookstride, rather than making unsolicited
comparisons with other services. Do not promise instant or exactly-once delivery,
arbitrary user-supplied transformation scripts or customer self-hosting.
On Hookstride, users can configure incoming routing from their project's
Connections page, subject to project permissions.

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
debugging. A signed-in member with the required role can use the project
dashboard to create, view, rename, update the HTTPS receiving URL, enable or
disable, and delete unused destinations. Support explains these steps but
does not perform changes. Destinations with delivery history or
routing dependencies must be disabled instead of deleted. Changes to a URL do
not rotate signing credentials or replay events. Never share credentials,
signing secrets, or sensitive webhook payloads in support.

## Project ID and project overview
From Dashboard, each existing project card displays a labeled **Project ID**
and a **Copy ID** button. Open a project to see the same Project ID on its
overview, next to its name and details; copy it there too. Project IDs are
ordinary non-secret resource identifiers, not project API keys or Control
API management tokens. There is no need to extract the ID from the browser
URL or create another project. A project ID identifies one project, while
a Source ID identifies an incoming connection within a project. Always
check the selected project before managing connections, credentials or events.

## Source IDs and incoming connections
To locate a Source ID, open the selected project's **Connections** page.
In **Connect a sender**, existing incoming sources display a labeled
**Source ID** with a **Copy ID** control. The currently selected source
also shows its ID in **Confirm a real delivery**, beside the incoming HTTPS
URL. The Source ID is an ordinary identifier, not a credential. Keep the
source's signing secret private. There is no separate source-detail page,
and the project page's browser URL does not contain a source ID.
The Source ID also appears in the signed incoming HTTPS URL, but users
should not have to extract it manually. Never invent navigation pages
or advise customers to find an ID in a non-existent browser route.

## Incoming webhooks and routing
Incoming connections let a supported provider send events into Hookstride.
Use the dashboard to create, view, rename,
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
safe delivery status summaries. Use the dashboard or authorized developer
tools for project setup, destination/routing changes, tests, replay, alerts
and permitted team changes. Support cannot expose other projects,
credentials, request bodies, private logs, or customer records.

## Plans, usage and payments
The pricing page and authenticated billing dashboard provide current plan
prices, quotas, credits and payment status. Use the project's own billing view
for its active entitlement. Free provides a monthly accepted-event allowance,
Team is a prepaid access period with a monthly accepted-event allowance, and
Flex uses prepaid event credits. The paid plans do not automatically bill
overage charges or renew subscriptions. When the applicable allowance or
credits run out, new event intake is restricted; it is not silently billed.
Do not tell customers they will be charged an automatic overage or that only
successful deliveries count. Billing disputes, refunds, or unexpected payments
should be handled through a reviewable support ticket for human assistance.
The assistant cannot issue refunds, change plans or payment settings, or
perform sensitive account actions such as MFA and API key management.

## Display currency and GHS charges
Pricing and Billing can show Ghanaian cedis (GHS), US dollars (USD) or euros
(EUR). Automatic display uses GHS for Ghana, EUR for euro-area countries and
USD elsewhere or when location is unknown. Customers can choose a different
display currency. Converted prices are estimates with a reference-rate date;
GHS plans are still charged in Ghanaian cedis and the exact GHS amount is shown
before checkout. The customer's bank applies its own conversion rate and may
charge fees. If reference rates are unavailable or stale, exact GHS prices are
shown. Changing the display currency does not convert credits, alter plan
prices or change historical payment/refund currencies. Never promise the
displayed USD/EUR estimate will equal the final card charge.

## Delivery health and queue status
The project's overview shows Ready to send, Scheduled, In progress and Longest
ready wait, plus recovered deliveries and completed results. Scheduled events
are waiting until their next eligible attempt. Interrupted attempts can await
automatic recovery; contact Hookstride Support if delays persist. If destination
credentials are unavailable, contact Support without pasting credentials into
chat. A Queue clear label means no queued work was observed in that snapshot;
it does not prove historical availability or receiver reachability. Completed
delivery success excludes events still waiting and is not a billing allowance
counter. Live-update failures preserve the last snapshot and mark updates as
unavailable. Activity provides per-event timelines, HTTP status, duration and
redacted request/response details; filters and bounded CSV/JSON exports are
available in the dashboard. CLI stats shows lifetime totals with a different
denominator; inspect installed help for newer metrics commands.

## Event allowance and billing measurement
The published Billing and Refund Policy, section 3 ("What counts as a billable
event?"), states that each **newly accepted event** uses one applicable event
unit, whether its eventual webhook delivery succeeds or fails. A request
rejected before acceptance uses no event unit. Automatic delivery retries
of the same accepted event do not consume more units. Valid idempotent
duplicates of the same event do not consume a second unit. A manual replay is
a new processing action and consumes one unit. Outbound fan-out consumes one per destination. One distinct incoming provider notification counts once even if several or no destinations match. Project activity is reported by calendar month, but the allowance is workspace-wide. Free resets each calendar month; Team resets at the next verified paid 30-day period. Unused Team units expire, and an early renewal queues the next period without refilling the current one. Eligible Flex credits carry forward and are used after available Team units.
Refer customers to https://hookstride.com/billing-policy for this policy.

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

Current CLI releases default to production. For a production account,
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
Management, listing and account-scoped CLI operations use a Control API
token issued for the selected environment from the dashboard. To submit a
test event with `events send DESTINATION_UUID --wait`, the CLI instead asks
for a separate project delivery API key. Do not swap these credentials.
Open `hookstride --env production console`, enter `auth login` and provide
the Control token in the terminal's hidden prompt. Select a project with
`projects use PROJECT_UUID`; then use `help` and commands such as
`events show EVENT_UUID`, `events list --status failed`, and
`billing history` to inspect the current project. Current releases default to
production; explicitly use `--env production` for production credentials.
Only share non-secret command output when asking Support for assistance.
Account, project and token permissions apply to CLI requests.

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
you are viewing. The dashboard and authorized developer tools enforce
your current role. Owners, administrators, developers, and read-only members
have different permissions depending on the resource. Each action is
authorized by the server; support cannot assume the user's role or grant
access to another project.

## Deliveries, event replay and activity
Webhook event history records the status and attempts of deliveries, including
pending, delivering, delivered, or failed outcomes. Eligible failures can be
retried. Authorized users may replay eligible deliveries from the dashboard.
Test events and replay each use one accepted-event
unit and require explicit confirmation before dispatch. Receivers must handle possible duplicate
deliveries safely. Support can explain safe diagnostic summaries but cannot
disclose raw webhook payloads or private system logs.

## Billing and account security
The dashboard shows prepaid plan status, project-scoped usage, payment
records, and eligible security controls such as credential rotation and MFA
management. The pricing and billing pages are the authority for current
entitlements and amounts. Support can explain account features but cannot
issue refunds, complete payments, reveal secrets, bypass MFA, or recover
another user's account. Escalate disputes and protected changes to human
support.

## Account registration, login and Google sign-in
New customers can create a workspace using the signup page with an email address and workspace name, or choose Create account with Google. Existing customers use Sign in, submit their email, and verify the sign-in code, or choose Continue with Google. Signing in is not the same as registering: use the signup option to make a new account. An authenticator step can follow email or Google sign-in for protected operations. If email verification does not arrive, check the address and mail filtering, then retry sign-in. Never ask a user to paste a verification code into Support chat. For help with a locked account, use the account-support contact form.

## Authenticator, recovery codes and MFA
In Dashboard > Authenticator, view whether two-step verification is active. When prompted during sign-in or setup, use an authenticator app to scan the QR code (or use the displayed setup details), then enter its current code. Save the single-use recovery codes shown in the secure modal; they cannot be retrieved later. To replace exposed or lost recovery codes while still able to verify, open Authenticator > Replace recovery codes, enter a fresh authenticator or unused recovery code, and save the replacement set. Generating replacement codes revokes the previous set. If both the authenticator and recovery codes are lost, contact account support for independent identity review. Email verification alone cannot reset or bypass MFA. Support can explain these steps but cannot disable MFA, see codes or perform account recovery by chat.

## Workspace projects and environments
Dashboard > Overview lists accessible workspace projects and lets owners or administrators create a project in an eligible workspace. Select a project before managing its destinations, connections, API keys, activity, usage, team or billing. A workspace can contain multiple projects; project boundaries isolate event history, API keys, billing, credits and payments. A test or staging project does not share its billing balance with Production. Roles and available actions depend on membership. If the wrong project is selected, return to Dashboard and open the intended project before proceeding. Support may explain selection and read authorized project summaries but cannot switch permissions or transfer data between projects.

## Project API keys
To issue a project delivery API key, sign in, select the correct project, open API keys in the project navigation, enter a key name, choose its expiration period, and select Generate API key. Copy the secret from the one-time modal before clicking Done; later only its masked identifier and metadata are available. This project-scoped key authorizes event submission for that project, not account-wide management. For existing keys, the same page lists active or revoked status and offers Rotate, Revoke and Delete when permitted. Rotation creates a new secret and requires updating the application using it; revocation stops its use, and deletion is permanent. Store keys privately outside client-side/browser code. Support can explain every operation and troubleshoot errors without seeing the key, but cannot create, rotate, revoke, reveal or delete keys on a customer's behalf.

## Control API management tokens
Use Dashboard > Control token (Control API access) to issue an account-wide management token. Choose a purpose label and an expiration period, then Generate token and copy its value from the one-time modal. These credentials can manage account resources and are more powerful than a project delivery API key; the label is not an access restriction. Previously generated tokens are listed with masked identifiers, created/last-used dates, expiry and status. Select Revoke for an active token when it should no longer work, then update affected integrations. The original full token cannot be recovered from history; issue a new token if lost. Use management tokens for authorized CLI Control API operations; do not use them as event-submission keys. Support can explain creation, viewing metadata and revocation but cannot issue, reveal, revoke or otherwise manage tokens through chat.

## Incoming connections and provider verification
In a project, open Connections > Connect a sender. Enter a source name, select the provider (Custom, Paystack, GitHub or Stripe), choose a routing mode and provide verification details where requested. Configure the corresponding provider to send events to the displayed incoming URL. For provider-signed events, use the verification secret from the provider's own settings; custom connections may issue a one-time signing secret. Copy any newly displayed secret from its modal and store it securely; Support never needs it in chat. Sources can be viewed, updated, enabled, disabled or deleted subject to permissions and dependencies. Support can guide source setup but cannot perform connection changes or display or change provider secrets through conversation.

## Routing rules, reference bindings and event selection
Under Connections, choose a source and an active destination to route incoming notifications. Event-rules routing can use event patterns such as a specific event type or * for all supported events; optional match fields narrow which events are forwarded. A default destination is optional. Reference-binding routing associates an incoming reference with a destination, and uses registration keys where needed to authorize a reference registration. Review active route rules, bindings and selected destination before testing. When events do not arrive, check the provider's subscription to the event, source verification, source status, matching pattern, destination activation and activity log. Only supported provider and routing combinations are offered by the dashboard. Support can explain these operations; use the dashboard or authorized developer tools for changes. Secret rotation stays in secure controls.

## Destination lifecycle and signing secrets
Open the project's Destinations page to add an HTTPS receiver URL and destination name. The receiver should accept signed POST requests and return a successful HTTP response after processing. You can review destinations, update names and URLs, pause/resume delivery, rotate signing secrets, and delete a destination only when it has no delivery history or routing dependencies. Otherwise disable it instead. When a secret is first issued or rotated, copy it from the one-time modal; update the receiving application's verification configuration immediately after rotation because the old secret no longer verifies. The receiver's 401 invalid_signature response usually calls for checking signing configuration and clock skew. Support can guide these steps and propose reviewed CRUD destination changes with explicit approval, but never access secret values or rotate them in chat.

## Sending events, delivery attempts and activity
The standard outgoing API sends to one destination. To send one confirmed
business event to several project destinations, the optional
`POST /api/v1/events/fanout/` endpoint requires a stable Idempotency-Key,
checks every destination, and creates independently delivered events. Use
`deliveries` to assign each destination its own event type and payload; distinct
destination IDs may share one URL. The original common `endpoints`,
`event_type`, `payload` shape remains supported. Each recipient counts as
one accepted event unit, and the entire request is rejected
if quota or destination validation fails; duplicate requests with the same
key and contents do not consume additional units. Never send sensitive raw
payloads or keys to Support for troubleshooting.
Use the developer documentation to submit a signed request with a project delivery API key to a configured destination. The project overview shows accepted events this month, delivered, failed, monthly allowance and recent activity; updates refresh while the dashboard is visible. Activity lists per-event status, source, destination, attempts and timestamp, with filters and detail pages. Pending or delivering events may eventually become delivered or failed. Open an event's details to inspect attempts and returned HTTP status. Automatic retries may occur for eligible failures. Authorized users can manually replay where that action is available; replay is a new processing action and may use another unit. A failed event does not prove the receiver is offline: inspect the status (401, 403, 5xx, timeout), signing settings and relevant attempts. Support can help with redacted diagnostics, not raw secret payloads or private system logs.

## CLI installation and event testing
Hookstride has an official CLI. Install with uv tool install hookstride-cli or pipx install hookstride-cli, then run hookstride --version and hookstride --help. Open the interactive console with hookstride --env production console; use auth login to enter a production Control API token through the terminal's private prompt. Select a project with projects use PROJECT_UUID, then inspect projects, destinations, events, incoming routing, usage and billing through supported commands. For a real event test, use events send DESTINATION_UUID --wait: this command requests a separate project delivery API key, not the Control token. events show EVENT_UUID displays attempts and statuses; events list --status failed lists failures. Other commands vary by installed version; help shows the available syntax. Do not paste credentials or secrets into Support chat, screenshots or command history.

## Team invitations, roles and workspace ownership
Workspace owners or authorized administrators can open a project > Team to invite a colleague by email and assign an allowed role. Existing members and pending invitations appear there. Authorized managers may change roles, remove non-owner members, revoke invitations or resend invitations. Role restrictions apply: only owners can manage certain administrator changes and billing. Workspace owners can initiate ownership transfer to an existing eligible member with an authenticator; the dashboard asks for the new owner's exact email and a fresh MFA code, then both parties must sign in again. Review recipient and permissions carefully before applying changes. Support can explain team access, invitations and transfer steps, but must not grant access, remove people or transfer ownership through chat.

## Plans, subscribing and making payments
Only the project owner can manage Billing for a selected project. Open that project's Billing page to see its current plan, renewal or access dates, usage and payment history. Free has a workspace allowance that resets each calendar month. Team offers a prepaid 30-day period and Flex offers prepaid blocks of event credits; unused eligible Flex credits carry forward. See the current workspace allowance, pricing and checkout for exact figures. Existing Team purchases retain their agreed allowance window. Check the page's displayed price before checkout. To choose Team or buy Flex credits, select the corresponding action, complete the external Paystack checkout, and return for payment verification if needed. Pending, abandoned and failed checkouts do not activate a plan or add credits. Team owners may opt in at checkout for recurring card payments every 30 days and can turn off future renewal in Billing; an already reserved payment may still complete. Mobile money requires manual renewal. Confirmed renewal failures disable future attempts. Hookstride does not bill automatic overages. Support can explain plans and direct users to secure checkout but cannot subscribe, change plans, process payments or create credits on a customer's behalf.

## Payments, refunds and billing disputes
The project's Billing page lists payment attempts with their references, plans, amounts and verified statuses, as well as provider-confirmed refunds when present. A checkout left unfinished can show Abandoned; pending and failed payments are not successful purchases. If payment succeeded but entitlement is missing, the owner should use the available Verify payment action with the original reference and inspect billing history for that project. Never share card details, payment PINs or login credentials with Support. Refund eligibility is determined by the published Billing and Refund Policy; it depends on verified payment status, usage and applicable terms. Support can explain the policy and help prepare a ticket for human review, but refund eligibility requires an independently verified successful payment and a policy review. Support cannot approve a refund, create a refund, promise an outcome or treat an unsuccessful checkout as refundable.

## Support assistance and sensitive self-service operations
Support knows the dashboard, API documentation, destinations, incoming connections, routing, delivery diagnostics, project usage, CLI, sign-in, MFA, team permissions, billing and payment policy. It can answer how-to questions about all these features. For project creation and updates, destinations, connections, routes, reference bindings, payload formatting, delivery tests/replay, failure alerts and permitted workspace invitations or member changes, Support explains the dashboard or authorized developer tools; it does not perform or prepare changes in chat. It can read current plan/usage/remaining units or credits and masked key metadata. It cannot issue, reveal, rotate, revoke or delete keys/tokens; manage MFA/recovery codes or ownership transfer; purchase, change billing or credits, verify payments or process refunds. Signing credentials are never shown to the assistant. These are explained as self-service steps in their protected dashboard screens. Payment and refund disputes require appropriate verification and human review. Support never asks users to paste secrets, raw payloads, passwords or authentication codes.

## Current service status and incident reporting
The official public status page at https://status.hookstride.com/ provides
production service observations, incident updates and scheduled maintenance.
It remains separate from the Hookstride application. Monitoring observations
are not a guarantee of individual webhook delivery or an SLA. A failed delivery
may occur when a customer's destination is unavailable even while Hookstride
is operational. For specific delivery issues, inspect the project's Activity >
event details, including HTTP-status-based troubleshooting guidance. Use the
public support form to report suspected service incidents without including
tokens or raw payloads. Do not claim current health without current evidence.

## Supported native providers and delivery formatting
The Integrations page at https://hookstride.com/integrations explains the two
workflows: send events from a backend through the outgoing API, or configure
incoming webhook verification and routing. Native incoming verification currently
supports Stripe, GitHub, Paystack and signed custom JSON. Stripe uses its
endpoint-specific signing secret; GitHub uses its webhook secret. For Paystack,
prefer the provider's dedicated whsec_ webhook signing secret when using its
timestamped signature mode. Older Paystack endpoints may require the
full-access sk_ API key for legacy signatures. Never present the full-access
key as mandatory for all Paystack incoming connections; advise customers to
avoid sharing it where dedicated signing credentials are available.
Events from other services also work with Hookstride when the customer's
backend verifies the upstream webhook and submits an authenticated outgoing
event. A sender under the developer's control can use a Custom incoming source
if it generates the documented timestamped JSON HMAC signature. Do not imply
that Custom automatically validates an unrelated provider's native signature.

Advanced routing and payload preview are capability-dependent. Never infer that
a project or source supports them merely because the feature is documented.
In Incoming, eligible rule-based sources display Use advanced conditions.
Combine 1–5 typed JSON rules using all (every rule must match) or any
(at least one must match). The operators are eq (typed scalar equality)
and exists (field presence, including explicit null). Use simple dotted object
paths such as data.status. Missing fields do not match eq; numeric 25 is not
the string "25". Do not combine advanced conditions with the legacy exact-field
selector. Event-type matching still applies. Managed Custom sources expose this editor only when their compatible Go
runtime and project capability are enabled. Other event-only sources do not. If it is absent, explain the supported
routing options or offer human support; never promise activation.

In Destinations, supported delivery contracts offer envelope, raw and mapped
JSON. Mapped JSON uses 1–24 destination fields referring to payload paths,
event.id, event.type, event.created_at or scalar constants, for example
{"order_id":"payload.data.id","event":"event.type"}. Missing source paths render
as null. Where Preview delivery payload is displayed, use synthetic sample
JSON and an event type, then select Preview JSON. The preview returns the
rendered body and byte size using fixed example metadata; it does not send
a webhook, save configuration, create an event or consume event allowance.
Do not request real customer payloads or secrets. If preview is not available,
direct the customer to supported delivery settings and documentation.
See https://hookstride.com/docs#inbound-routing and
https://hookstride.com/docs/reference for the conditional API contract.

Incoming event routes can filter event types and optional exact fields;
multiple matching rules may deliver to several destinations, within configured
fan-out limits. Trusted reference bindings associate an event reference with
an intended application. Destinations support a standard delivery envelope,
a JSON representation of the upstream payload, and bounded custom field
mapping. Each outgoing destination has a separate signing credential. The core
outgoing API does not automatically fan out one submission to arbitrary
destinations, and neither programmable transformation scripts nor upstream
signature impersonation are available. Support must not claim otherwise.

## Security, privacy and legal policies
The Security Policy, Privacy Policy, Terms of Service, Acceptable Use Policy, Cookies and Storage Policy, Billing and Refund Policy and Data Processing Addendum are available from the public website. For product-use questions, point users to the relevant current policy or customer help page. Never claim a policy or pricing term that is not published. For a suspected exposed key, direct the user to the appropriate secure API-key, Control-token, destination-signing or provider-verification controls and advise rotating or revoking the affected credential. For account takeover concerns and lost MFA, direct them to human account support. Support can explain public security safeguards and user controls but must not discuss private implementation, source code, deployment, databases, hosting providers or internal architecture.

## SDK releases and browser JavaScript

The [Language SDKs](/docs#language-sdks) section lists the available examples
and their release status. A source preview is not a registry release. Only
give an installation command from a documented, published package. The
Hookstride CLI (`hookstride-cli`) is a separate terminal tool, not the Python
SDK. For browser JavaScript, call your own backend and keep the project
delivery API key server-side. The [HTTP quickstart](/docs#quickstart) is an
integration path that does not require any SDK.

## Dead-letter handling and automatic replay availability

An ordinary retry occurs while a delivery still has attempts remaining.
Manual replay starts another delivery from eligible retained history.
Automatic replay after retry exhaustion is separate. A successful normal
retry does not prove that automatic replay ran. Use the customer's actual
Delivery settings and documented plan eligibility as evidence; if effective
availability is not shown, say that it cannot be verified for this account.
Do not claim a separate dead-letter queue or a replay attempt unless observed.

## Integration options and supported providers
Hookstride can verify incoming webhooks from **Paystack, Stripe, GitHub and signed Custom JSON**. Custom requires the documented signing format. For other providers, verify the event in your application first and send it through Hookstride’s outgoing API.

You can also send your own events to HTTP destinations from any server language. Are you receiving events from a provider or sending events to another app?

## Connecting an application
Start with one event and one destination in a test project. Add the HTTPS address of the app that should receive the event as a destination.

- **Receive a provider event** — If incoming connections are available, open Connections → Connect a sender, choose the provider and route it to that destination. Copy the incoming URL into the provider’s webhook settings and configure verification in the dashboard.
- **Send your own event** — Use the outgoing API from your server with a project delivery key and the destination ID. Keep the key out of browser code and chat.

Send a test event and check delivery activity for the receiver’s HTTP response. Which direction do you need help with?

## Online store payment and order events
For a store, start with the event that should trigger the next step.

- **Receive payments** — Add your app’s HTTPS payment handler as a destination. If incoming connections are available, connect your payment provider to it and register the incoming URL with that provider. Verify the forwarded signature and confirm the payment amount, currency and order before fulfilment. Handle duplicates so one payment only fulfils one order.
- **Notify another system** — After your server confirms payment, send an event such as `order.paid` through the outgoing API to a warehouse or notification service. Reuse the same idempotency key when retrying the same submission.

Which payment provider are you using, or is your store sending its own events?

## Server example for sending an order event
For Node.js 18 or later, call this from server code after confirming payment. Pass the trusted API base URL from the quickstart, the authorization value, the destination UUID and a unique order ID. Build the authorization value on the server by joining `Bearer` and your project delivery key with a space.

```js
async function sendPaid(base, authorization, endpoint, orderId) {
  const headers = new Headers()
  headers.set('Authorization', authorization)
  headers.set('Content-Type', 'application/json')
  headers.set('Idempotency-Key', 'order-paid-' + orderId)
  const response = await fetch(new URL('/api/v1/events/', base), {
    method: 'POST',
    redirect: 'error',
    headers,
    body: JSON.stringify({
      endpoint,
      event_type: 'order.paid',
      payload: { order_id: orderId }
    }),
    signal: AbortSignal.timeout(10000)
  })
  if (!response.ok) throw new Error('Submission HTTP ' + response.status)
  return response.status
}
```

Use a test order first. Retry an uncertain submission with the same key and payload. Acceptance is separate from delivery. Check delivery activity and handle duplicate events in the receiver.
