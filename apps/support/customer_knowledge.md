# Approved Hookstride Support Knowledge

This file contains customer-facing support guidance only. Each section must be
reviewed against the published product documentation before changing it.
Never add repository locations, source code, infrastructure details, deployment
instructions, credentials, internal API paths, database information, server
addresses, operational runbooks, or customer data.

## What Hookstride does
Hookstride helps applications send and receive HTTP webhooks reliably, without
having to build the entire delivery and retry system themselves.

- **Send webhooks:** Your application submits an event to a destination through
  the project API. Hookstride signs outgoing requests and retries eligible failures.
- **Receive webhooks:** Connect supported senders such as Stripe, Paystack or
  custom HMAC sources, verify the incoming notification and route it to the
  appropriate destination.
- **Monitor and recover:** Inspect delivery attempts and searchable event
  history, identify failures, and replay events using supported recovery tools.
- **Manage your integration:** Use the dashboard, API v2 and CLI to work with
  projects and destinations. Features and limits follow the applicable plan.

For example, an online store can send an order event to its fulfilment service,
track whether it was accepted and inspect any delivery failures. Hookstride
transports events: it does not itself process payments, send SMS, push
notifications or emails, or execute your business logic. Receivers must handle
possible duplicate deliveries.

Start with the [Quickstart](https://hookstride.com/docs#quickstart) or see
[how it works](https://hookstride.com/how-it-works). Are you looking to send
events from your application, or receive webhooks from another service?

## Hookstride capabilities and workflows
Hookstride supports outgoing signed webhook delivery and incoming verification
for supported sources including Stripe, Paystack, GitHub and custom HMAC senders. Outgoing events have automatic retries for eligible
failures, idempotent ingestion, searchable logs, delivery attempts and replay.
Incoming routes support event-type patterns, exact field matching, trusted
references and one-to-many delivery. An outbound fan-out API supports sending
one business event to several destinations. Supported delivery formats include
the standard envelope, original JSON and declarative field mapping, where
supported by the destination and project. Original JSON does not preserve
upstream request bytes. The dashboard,
API and CLI provide project, destination and delivery-management workflows.
Free, Flex, Team and Custom provide free or prepaid usage without surprise
postpaid overages. Explain Hookstride's actual features and plan limitations clearly.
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
debugging. A signed-in member with the required role can use the reviewed
Support action form to create, view, rename, update the HTTPS receiving URL,
enable or disable, and delete unused destinations. Every change requires a
preview and explicit confirmation. Destinations with delivery history or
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

## Is Hookstride right for my application?
Hookstride is useful when an application needs dependable signed webhook delivery,
retry and recovery, routing across destinations, and delivery history without
building and operating all of those systems independently. Accepted events can be
retried according to delivery policy; successful receiver processing is not guaranteed.
A single simple low-risk integration or an existing mature queue, signing, monitoring
and recovery platform may not need Hookstride. Explain the tradeoff and ask whether
the user sends application events, receives provider notifications, or is improving
an existing system; do not pressure users to adopt or promise guaranteed outcomes.

## Projects and account data
Select the correct workspace and project when reviewing events or usage.
Account-specific assistance is available only to signed-in members with
permission to access the selected project. Support can check the project's
name, workspace, destination count, incoming connection count and selected
safe delivery status summaries. Project setup, destination/routing changes, test deliveries, replay, alerts and
permitted team changes use separate review forms and require explicit confirmation. Support cannot expose other projects,
credentials, request bodies, private logs, or customer records.

## Plans, usage and payments
The pricing page explains Free, Flex, Team and Custom. Use the authenticated
workspace billing view for the owner’s effective entitlement, purchased terms,
payment status, balances and checkout amount. Existing purchases keep their
recorded metering terms. Free included allowance resets each calendar month; unused
Free allowance does not carry over. Only unused active Flex prepaid credits carry
forward under recorded eligibility and purchase terms. Team included allowance
resets each 30-day paid period; unused Team allowance expires and does not roll
over. Custom included monthly allowance resets each contracted period without
automatic carryover unless explicitly provided in the contract. Separately purchased
Flex credits retain their own recorded terms even alongside an eligible paid plan. There are no surprise postpaid overages. Optional renewal or top-ups,
where offered, require the workspace owner's express authorization; do not
promise automatic replenishment. Already-funded events continue delivery and
eligible credit-held events follow the rules in the Billing and Refund Policy.
Billing disputes, refunds or unexpected payments belong in a reviewable
support ticket. Support cannot issue refunds, change plans, payment settings
or sensitive account security controls.

## Credit exhaustion and held receipts
Already-funded events continue according to their normal delivery and safety
rules. Under the eligible bounded hold contract, outbound v2 callers send
`X-Hookstride-Accept-Held-Events: 1` as a request header, not a response
header, to negotiate an HTTP 202 receipt with
status `held_for_credits` and `credit_hold_expires_at`. The hold is at most
24 hours, subject to limits; 202 is neither funded nor delivered. Verified
inbound callbacks use their provider contract. Replenishing eligible credits
before the deadline funds the original admission once, retaining its event
ID and route. Do not resubmit an already-held event; use its original
ID and a project key with events:read to poll GET /api/v2/events/{id}/.
An expired hold is not delivered or charged and cannot be
revived by a later purchase. A full hold buffer returns HTTP 429 and
Retry-After; a busy or uncertain admission may return HTTP 503. Respect
retry guidance and use the original key and payload only for an unaccepted
or uncertain submission; inspect accepted IDs first. A confirmed 202 hold
is not an uncertain admission and should not be submitted again.
Do not tell customers that a hold or paid top-up was completed without
verified evidence. No automatic overage or guaranteed retention is implied.

## White-label portal, retention and capacity
Free uses Hookstride branding and seven-day event retention. Under the
paid-plan terms Flex, Team and Custom include portal branding (name, accent
and logo). Team and Custom include one customer-owned verified portal
subdomain; Flex has a separate annual domain-hosting option subject to the actual offer. Customers
supply their own domain; never claim that Hookstride registers it or that DNS
proof or HTTPS activation already succeeded. Custom permits seven to ninety
included retention days, with additional thirty-day steps through 360 days,
and configurable projects, credits and shared delivery capacity. Capacity
above the included or supported self-service range requires a commercial
quote. Paid plan features and domain activation follow the verified account's
entitlement and setup; shared capacity is not an uptime or latency SLA.
Flex, Team and Custom include mTLS under their applicable terms; Team and
Custom include SAML SSO. Never infer configured credentials or access from
plan names alone.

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
The Billing and Refund Policy (https://hookstride.com/billing-policy) meters
newly accepted events, regardless of their eventual delivery outcome. Under
payload-credit terms, each started 64 KiB of the original uncompressed
payload consumes one credit, from 1 credit up to 4 for a 256 KiB maximum.
Automatic delivery retries, same-event automatic recovery and valid idempotent
duplicates consume no extra credits. Manual replay uses normal admission
metering. Rejected requests consume none. Outbound fan-out meters each
accepted destination; a distinct verified inbound notification meters once
regardless of its matching destinations. Existing purchases retain their
recorded event-based terms. Workspace production balances are shared across
eligible projects; a project’s accepted-event count is not its own independent
credit balance. Free included allowance resets monthly. Only unused active Flex
prepaid credits carry forward under their recorded terms. Unused Team included
allowance expires each 30-day paid period; Custom included monthly allowance resets
at the contracted period without automatic carryover unless explicitly contracted.
Testing uses separate accounting;
do not infer its balance from Production.

## Troubleshooting and human assistance
For a bare 429 or 503, clarify whether the code came from the Hookstride event API or the receiving destination. Retain the immediately previous status and stage clarification when the user answers. A 429 intake rejection can mean quota, rate or hold capacity; inspect the non-secret error code and Retry-After, never assume a receiver failed. If rejected, retry the same logical event with the original idempotency key after the limit clears. If an accepted event ID or 202 held receipt already exists, poll the original rather than re-POSTing it.
For delivery problems, provide the project, event ID, destination ID, HTTP
status and approximate UTC window. Never include access tokens, signing keys,
authentication or recovery codes or raw customer payloads. When an explicit
request for a human is submitted in verified support chat, follow the
ticket receipt: an open request waits for an agent to claim it; assigned
or replied statuses appear only when confirmed. A guest may need to submit
the contact form or verify their email. Unresolved issues, account recovery,
security and billing disputes can use the support desk. No chat message or
short acknowledgment authorizes sensitive actions. Never attach transcripts
without a reviewed opt-in.

## Command-line interface (CLI)
Hookstride CLI 1.2.0 is published on PyPI for Python 3.11 or newer.
Install the latest release with `uv tool install hookstride-cli` or
`pipx install hookstride-cli`. Upgrade an existing installation with
`uv tool upgrade hookstride-cli` or `pipx upgrade hookstride-cli`.
In an active virtual environment, `pip install -U hookstride-cli` upgrades to the
latest release. Pin a version only when explicitly needed for reproducibility.
Check `hookstride --version`
and `hookstride --help`. CLI 2.0.0 is a source candidate, not a PyPI release.
See https://hookstride.com/docs#cli-console for version compatibility.

Production defaults to API v1; development defaults to API v2. Put global
`--env production` or `--env dev` and, when deliberately overriding version,
`--api-version v1` or `--api-version v2` before the command. There is no automatic
API-version fallback. Check endpoint status using `hookstride status` or
`hookstride --env dev --api-version v2 status`; compatibility does not establish
production v2 availability. Use environment-specific credentials. For example,
`hookstride --env production console` opens the interactive console and
`hookstride --env production projects list` lists permitted projects. The CLI
supports account-scoped listing, project management, delivery history, metrics,
incoming routing, usage and billing as allowed. For standalone commands, supply
`HOOKSTRIDE_CONTROL_TOKEN` using a hidden terminal prompt or secret manager; console
`auth login` is for the console session only. Never put the token in a command or chat.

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
you are viewing. Support offers only the actions your current role permits,
and checks that role again when you confirm. Owners, administrators, developers, and read-only members
have different permissions depending on the resource. Each action is
authorized by the server; support cannot assume the user's role or grant
access to another project.

## Deliveries, event replay and activity
Webhook event history records pending, held for credits, delivering, delivered,
failed and expired-for-credits outcomes where the applicable receipt contract
uses those statuses. Eligible failures can be retried; eligible retained
deliveries can be manually replayed by authorized users from the dashboard
or a confirmed Support action. Manual replay and live test sends follow
normal admission metering. Ordinary retries and eligible automatic recovery
of the same event do not create a new charge. Receivers must handle duplicates
safely. Support can explain safe diagnostic summaries but cannot disclose raw
webhook payloads or private system logs.

## Billing and account security
The dashboard shows prepaid plan status, workspace balances and project usage, payment
records, and eligible security controls such as credential rotation and MFA
management. The authenticated billing view is the authority for effective entitlements and checkout amounts. Support can explain account features but cannot
issue refunds, complete payments, reveal secrets, bypass MFA, or recover
another user's account. Escalate disputes and protected changes to human
support.

## Account registration, login and Google sign-in
New customers can create a workspace using the signup page with an email address and workspace name, or choose Create account with Google. Existing customers use Sign in, submit their email, and verify the sign-in code, or choose Continue with Google. Signing in is not the same as registering: use the signup option to make a new account. An authenticator step can follow email or Google sign-in for protected operations. If email verification does not arrive, check the address and mail filtering, then retry sign-in. Never ask a user to paste a verification code into Support chat. For help with a locked account, use the account-support contact form.

## Authenticator, recovery codes and MFA
In Dashboard > Authenticator, view whether two-step verification is active. When prompted during sign-in or setup, use an authenticator app to scan the QR code (or use the displayed setup details), then enter its current code. Save the single-use recovery codes shown in the secure modal; they cannot be retrieved later. To replace exposed or lost recovery codes while still able to verify, open Authenticator > Replace recovery codes, enter a fresh authenticator or unused recovery code, and save the replacement set. Generating replacement codes revokes the previous set. If both the authenticator and recovery codes are lost, contact account support for independent identity review. Email verification alone cannot reset or bypass MFA. Support can explain these steps but cannot disable MFA, see codes or perform account recovery by chat.

## Workspace projects and environments
Dashboard > Overview lists accessible workspace projects and lets owners or administrators create a project in an eligible workspace. Select a project before managing its destinations, connections, API keys, activity, usage, team or billing. A workspace can contain multiple projects; project boundaries isolate event history, credentials and resources. Production allowance and credits are workspace-scoped; Testing has separate accounting and must never consume Production allowance. Roles and available actions depend on membership. If the wrong project is selected, return to Dashboard and open the intended project before proceeding. Support may explain selection and read authorized project summaries but cannot switch permissions or transfer data between projects.

## Project API keys
To issue a project delivery API key, sign in, select the correct project, open API keys in the project navigation, enter a key name, choose its expiration period, and select Generate API key. Copy the secret from the one-time modal before clicking Done; later only its masked identifier and metadata are available. This project-scoped key authorizes event submission for that project, not account-wide management. For existing keys, the same page lists active or revoked status and offers Rotate, Revoke and Delete when permitted. Rotation creates a new secret and requires updating the application using it; revocation stops its use, and deletion is permanent. Store keys privately outside client-side/browser code. Support can explain every operation and troubleshoot errors without seeing the key, but cannot create, rotate, revoke, reveal or delete keys on a customer's behalf.

## Control API management tokens
Use Dashboard > Control token (Control API access) to issue an account-wide management token. Choose a purpose label and an expiration period, then Generate token and copy its value from the one-time modal. These credentials can manage account resources and are more powerful than a project delivery API key; the label is not an access restriction. Previously generated tokens are listed with masked identifiers, created/last-used dates, expiry and status. Select Revoke for an active token when it should no longer work, then update affected integrations. The original full token cannot be recovered from history; issue a new token if lost. Use management tokens for authorized CLI Control API operations; do not use them as event-submission keys. Support can explain creation, viewing metadata and revocation but cannot issue, reveal, revoke or otherwise manage tokens through chat.

## Incoming connections and provider verification
In a project, open Connections > Connect a sender. Enter a source name, select the appropriate provider (for example Custom, Paystack, GitHub or Stripe), choose a routing mode and provide verification details where requested. Configure the corresponding provider to send events to the displayed incoming URL. For provider-signed events, use the verification secret from the provider's own settings; custom connections may issue a one-time signing secret. Copy any newly displayed secret from its modal and store it securely; Support never needs it in chat. Sources can be viewed, updated, enabled, disabled or deleted subject to permissions and dependencies. Support can guide source setup and can prepare reviewed connection changes for explicit approval, but it cannot display or change provider secrets through conversation.

## Routing rules, reference bindings and event selection
Under Connections, choose a source and an active destination to route incoming notifications. Event-rules routing can use event patterns such as a specific event type or * for all supported events; optional match fields narrow which events are forwarded. A default destination is optional. Reference-binding routing associates an incoming reference with a destination, and uses registration keys where needed to authorize a reference registration. Review active route rules, bindings and selected destination before testing. When events do not arrive, check the provider's subscription to the event, source verification, source status, matching pattern, destination activation and activity log. Only supported provider and routing combinations are offered by the dashboard. Support can explain these operations and prepare reviewed destination, source or routing changes with explicit confirmation; secret rotation stays in secure controls.

## Destination lifecycle and signing secrets
Open the project's Destinations page to add an HTTPS receiver URL and destination name. The receiver should accept signed POST requests and return a successful HTTP response after processing. You can review destinations, update names and URLs, pause/resume delivery, rotate signing secrets, and delete a destination only when it has no delivery history or routing dependencies. Otherwise disable it instead. When a secret is first issued or rotated, copy it from the one-time modal; update the receiving application's verification configuration immediately after rotation because the old secret no longer verifies. The receiver's 401 invalid_signature response usually calls for checking signing configuration and clock skew. Support can guide these steps and propose reviewed CRUD destination changes with explicit approval, but never access secret values or rotate them in chat.

## Sending events, delivery attempts and activity
The standard outgoing API sends to one destination. Use
`POST /api/v2/events/fanout/` to send one confirmed business event to several
project destinations, with a stable Idempotency-Key. Use `deliveries` for
recipient-specific event types and payloads, or `endpoints`, `event_type`
and `payload` for shared data. Each accepted destination is metered under
the active terms. Identical requests with the same key do not consume extra
credits. Invalid destination validation rejects the request.
For v2 clients that negotiate a held receipt, HTTP 202 means an eligible event
was durably held for credits, not delivered or funded. HTTP 201 is a new funded
admission and HTTP 200 can be an idempotent duplicate. An uncertain response is
not proof of rejection; reuse the same idempotency key and payload. Inspect
the returned event ID and delivery attempts. Never submit credentials or raw
payloads to Support. On receiving 429 or 503, observe Retry-After and the
error type. A 409 means the same key conflicts with a prior submission.

## CLI installation and event testing
Use the published CLI 1.2.0 and its documented version. Control API tokens
authenticate account management; a separate project delivery API key sends
events. V1 payload files are limited to 64 KiB and v2 to 256 KiB. Both versions
accept a stable `--idempotency-key`. Example:
`hookstride --env dev --api-version v2 events send DESTINATION_UUID --type order.paid --payload-file order.json --idempotency-key order-12345 --wait`.
V2 alone supports negotiated 202 held receipts; a 429 rejection means no
event was accepted under that rejection contract. A known accepted/held ID
must be polled; do not re-POST merely because polling failed. The CLI
preserves the accepted ID even when polling fails. When it generated the
idempotency key, it returns that key; when you supplied a key, retain it yourself.
For an uncertain submission without a confirmed receipt, reconcile status and
reuse the same origin, API version, stable idempotency key and payload. The CLI
does not automatically retry or fall back to another API version.
Local forwarding via `listen` is a restricted preview; explain only for
authorized projects and never imply general availability. Use isolated
receivers you control and synthetic payloads in tests; never use production
for local experiments or share credentials, recovery codes or private payloads.

## Team invitations, roles and workspace ownership
Workspace owners or authorized administrators can open a project > Team to invite a colleague by email and assign an allowed role. Existing members and pending invitations appear there. Authorized managers may change roles, remove non-owner members, revoke invitations or resend invitations. Role restrictions apply: only owners can manage certain administrator changes and billing. Workspace owners can initiate ownership transfer to an existing eligible member with an authenticator; the dashboard asks for the new owner's exact email and a fresh MFA code, then both parties must sign in again. Review recipient and permissions carefully before applying changes. Support can explain team access, invitations and transfer steps, but must not grant access, remove people or transfer ownership through chat.

## Plans, subscribing and making payments
Only the workspace owner manages Billing for the selected project. Free's
payload-credit plan includes 50,000 monthly credits and 7 days of retention.
Flex prepaid packs are 25,000/$5, 100,000/$12.50, 250,000/$24.50 or
1,000,000/$62; retention is 30 days. Team starts at $35 for 250,000 credits
per 30-day period with 90-day retention. Custom starts at $100 for 1,000,000
monthly credits and configurable retention/capacity. Team marginal rates are
$3 per additional 100,000 credits up to 5M total, then $2 per 100,000 up to
10M. Custom rates are $2 and $1.50 per 100,000 over the respective bands.
Above 10M contact sales; a price estimate is not authorization to charge. These USD plan terms do
not replace recorded existing purchases or authorize a checkout. The actual
workspace billing catalog, terms and owner-approved provider checkout determine
what may be purchased and the precise currency amount. Never infer that a
displayed plan, optional renewal or add-on is effective for a particular
workspace. Pending, abandoned and failed checkouts do not activate a plan or
credits. Support cannot purchase, change plans, process payments, create
credits or verify or refund a payment through chat.

## Payments, refunds and billing disputes
The project's Billing page lists payment attempts with their references, plans, amounts and verified statuses, as well as provider-confirmed refunds when present. A checkout left unfinished can show Abandoned; pending and failed payments are not successful purchases. If payment succeeded but entitlement is missing, the owner should use the available Verify payment action with the original reference and inspect billing history for that project. Never share card details, payment PINs or login credentials with Support. Refund eligibility is determined by the published Billing and Refund Policy; it depends on verified payment status, usage and applicable terms. Support can explain the policy and help prepare a ticket for human review, but refund eligibility requires an independently verified successful payment and a policy review. Support cannot approve a refund, create a refund, promise an outcome or treat an unsuccessful checkout as refundable.

## Support assistance and sensitive self-service operations
Support knows the dashboard, API documentation, destinations, incoming connections, routing, delivery diagnostics, project usage, CLI, sign-in, MFA, team permissions, billing and payment policy. It can answer how-to questions about all these features. For project creation and updates, destinations, connections, routes, reference bindings, payload formatting, delivery tests/replay, failure alerts and permitted workspace invitations or member changes, Support can open a review form and require explicit approval. It can read current plan/usage/remaining units or credits and masked key metadata. It cannot issue, reveal, rotate, revoke or delete keys/tokens; manage MFA/recovery codes or ownership transfer; purchase, change billing or credits, verify payments or process refunds. Existing stored signing credentials are used by the normal delivery worker after an approved delivery action, never shown to the assistant. These are explained as self-service steps in their protected dashboard screens. Payment and refund disputes require appropriate verification and human review. Support never asks users to paste secrets, raw payloads, passwords or authentication codes.

## Current service status and incident reporting
The official public status page (linked on https://hookstride.com/) provides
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
incoming webhook verification and routing. Native incoming verification includes Stripe, GitHub, Paystack and signed
custom JSON; consult each provider's guide in the Integrations directory. Stripe uses its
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

Incoming event routes can filter event types and optional exact fields;
multiple matching rules may deliver to several destinations, within configured
fan-out limits. Trusted reference bindings associate an event reference with
an intended application. Where the project and destination support formats,
Delivery settings offers a signed standard envelope, the original data encoded
as JSON without the envelope, and field maps built from JSON paths and fixed
values. Mapping cannot execute user scripts. Hookstride signs the resulting
body with that destination's own credential; it does not forward the upstream
provider's signature. The single-destination outgoing API does not automatically fan out; use the
explicit v2 fan-out operation for intended destinations.

## Security, privacy and legal policies
The Security Policy, Privacy Policy, Terms of Service, Acceptable Use Policy, Cookies and Storage Policy, Billing and Refund Policy and Data Processing Addendum are available from the public website. For product-use questions, point users to the relevant current policy or customer help page. Never claim a policy or pricing term that is not published. For a suspected exposed key, direct the user to the appropriate secure API-key, Control-token, destination-signing or provider-verification controls and advise rotating or revoking the affected credential. For account takeover concerns and lost MFA, direct them to human account support. Support can explain public security safeguards and user controls but must not discuss private implementation, source code, deployment, databases, hosting providers or internal architecture.

## SDK releases and browser JavaScript
Hookstride has documented server-side SDKs for **Python, JavaScript/TypeScript,
Go, PHP, Java, Rust, Ruby and C++**.

- Go module v0.1.0 is documented as a published module using the legacy API v1.
- The documented Python, JavaScript/TypeScript, PHP, Java, Rust, Ruby and C++
  clients use source installation/build of the documented legacy transport.
  A source preview is not a registry release.
- For a v2-only environment, use the [HTTP quickstart](https://hookstride.com/docs#quickstart)
  until a compatible client release is documented. Changing the base URL
  does not change the API version compiled into an SDK.

The [Language SDK guide](https://hookstride.com/docs#language-sdks) has installation
instructions and examples by language, plus signature verification and
compatibility. The CLI is a separate terminal application, not the Python SDK.
For browsers, mobile apps and embedded devices, call your own server instead
of shipping project API keys in the distributed client.

## Dead-letter handling and automatic replay availability

An ordinary retry occurs while a delivery still has attempts remaining.
Manual replay starts another delivery from eligible retained history.
Automatic replay after retry exhaustion is separate. A successful normal
retry does not prove that automatic replay ran. Use the customer's actual
Delivery settings and documented plan eligibility as evidence; if effective
availability is not shown, say that it cannot be verified for this account.
Do not claim a separate dead-letter queue or a replay attempt unless observed.

## Integration options and supported providers
Incoming provider examples such as Paystack, Stripe, GitHub and Custom HMAC are not an exhaustive list. The public incoming-source catalog is separate from a workspace’s configured sources and managed setup availability. Use the reviewed catalog guidance backed by the Go registry for counts and verifier metadata; never infer a total from example provider names. Catalog-only entries without a supported verifier are not functional native integrations. The development and production setup capabilities are checked separately; select a provider offered in your project and use its documented verification credentials. Find the provider’s guide in the [Integrations directory](https://hookstride.com/integrations). Custom requires its documented signing format. For a sender without a compatible integration, verify its notification in your application first and submit an authenticated outgoing event.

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
  const response = await fetch(new URL('/api/v2/events/', base), {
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
