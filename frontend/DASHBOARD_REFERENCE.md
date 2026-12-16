# Dashboard reference integration

This adapts the single-file dashboard design to the existing authenticated
dashboard. The prototype is a design source, not a backend or a data source.

| Reference view | Hookstride route or component |
| --- | --- |
| App shell, navigation and quick actions | Dashboard layout and sidebar; same workspace/project links, sign-out and theme preference |
| Delivery overview, throughput, live stream and endpoints | Project overview; existing project usage, activity polling, delivery metrics and destination inventory |
| Delivery Inspector and event drawer | Existing Delivery Inspector list, filters, export, replay and request/response/attempt tabs |
| DLQ and recovery | Existing Issues and alert/recovery routes; existing plan and permission checks |
| Test Webhook Studio | Project-scoped destination selection and the existing signed receiver-test component |
| Inbound sources, destinations, routing and transforms | Existing Sources, Destinations, Connections and delivery-settings routes |
| Customer Portal | Shared Unavailable card with disabled controls in both modes |
| Support, projects, workspace/team, keys, MFA, billing | Existing pages and control API routes; no sample account, credential, quota or price values |

The top bar, brand, mode switch, KPI grid, and monitoring layout are shared
presentation components. They do not select a data source or invoke APIs.
Live and Test supply their own navigation, labels, and values. Both live themes
remain available, and Test Mode keeps the reference's dark palette. Testing uses the split-out reference screens, reserved example URLs and browser-local mock data. The sandbox sends no API requests,
including for simulated replay, delivery, invitations, billing or portal
actions. The global live support widget is not mounted there. The only shared
credential check is validating the existing local session cookie at the route
boundary; no project or backend data is loaded for the sandbox.

The zero-project onboarding card is the same component in both modes. Test
Mode project setup, typed deletion and sample Flex purchases only change isolated local data. In Live mode the onboarding card is rendered only when the
authenticated inventory successfully reports no projects in scope. Creation
uses the existing scoped project form and permission checks; inventory failures
keep the existing error state.

The live test studio sends the supported synthetic test only after explicit
confirmation. The live Customer Portal displays disabled controls and an
Unavailable badge until its APIs exist. Once those APIs have a verified,
project-scoped contract, replace the notice and disabled controls with real
capability-driven wiring. The live chart uses reported acceptance-time buckets;
it does not invent retry counts, ranges or percentiles.

## Local browser acceptance

From `frontend` after installing the pinned dependencies and Playwright
Chromium:

```sh
node tests/dashboard-reference/check.mjs
```

The fixture serves an in-memory, loopback-only control API and runs the real
Next routes and signed-test request/receipt flow. It does not contact hosted
staging or production, send a real webhook, or verify a hosted deployment.


## Live/Test implementation audit

The default dashboard aims to reuse presentation, not make the production
control-plane APIs behave like mocks. Demo configuration is entirely local to
this browser and signed session. On entering Test Mode, load that snapshot
before rendering either the starter data or an explicitly empty workspace. A
new sign-in or different device does not share that snapshot. Sample keys and
test tokens are never real credentials.

| Screen or tab | Current coverage and remaining parity work |
| --- | --- |
| Mode switch, project picker, navigation and no-project views | Shared header, rail pieces, project cards and empty state. Live keeps real permissions and error states; Test keeps its own projects. |
| Overview and activity | Shared metric, chart and stream presentation; Live pulls API buckets and shows unavailable percentiles rather than inventing them. Test derives chart and counts from saved simulated events. The 1h control is visibly unavailable while subhourly analytics is unsupported. |
| Analytics | Live has a dedicated view, timing stages, totals and allowance; Test has a dedicated analytics view using the shared chart and local totals; actual network timing stages are unavailable. |
| Delivery Inspector list and event details | The event drawer shares Request, Response, Attempts and Overview tabs. Both expose Deliveries/Attempts tabs and CSV/JSON exports. Live also has server paging and a full event detail page. Test keeps local mock search and a distinct record per simulated replay. |
| DLQ & Recovery | Live groups recent issues and enforces plan and role. Test has local failed/retrying rows, with simulated bulk replay limited to Flex and Team; time windows and grouping still differ. |
| Test Webhook Studio | Both review before dispatch. Live uses the real signed-test confirmation flow; Test simulates selectable response status and never sends outbound requests. Empty destinations disable dispatch. |
| Inbound Sources | Live source detail has credentials, routes, recent deliveries and signed test. Test has local source add/edit/pause, filters, copy, routing summary, and scoped recent deliveries. Live credentials and complete routing controls are not shared. |
| Destinations, Delivery and Health | Test uses local destination edit and policy, typed delete, and health derived from mock events. A reachability probe remains unavailable in Test. Live retains real destination delivery and health routes. |
| Routing & Transforms | Test can save, pause and delete local connections and preview a JSON transform; it does not have the full Live connection wizard or execute a backend transform. |
| Customer Portal | Shared Unavailable panel and disabled controls. |
| Alerts Settings, Activity, Muted issues | Shared tabs. Test has local mutes and simulated notification records. Real channel credentials, thresholds, budgets and recovery remain in Live and are not submitted by Test. |
| Support & Docs | Live uses public help and customer support; the staff inbox remains staff-only. Test diagnostics use only the active project's mock events and keep mock tickets locally. |
| Workspace settings General and Team | Shared tabs and organization/invitation grid. Test can rename and manage mock invitations/roster. Live retains owner/admin operations; ownership transfer and workspace lifecycle are not simulated yet. |
| Project settings General, Access, Usage, API keys, Recovery | Shared tab names and styling. Test can rename, see local roster and usage, make mock keys and store a mock recovery preference. Live retains actual permissions, advanced recovery settings and key lifecycle. |
| Billing Overview, Plans & credits, Payment history | Shared tabs. Test plan changes and purchases use a local ledger, no checkout. The payment/refund/renewal subflows remain Live-only. |
| Account General, Security, Control tokens | Shared tabs and unavailable email/session controls. Test can toggle a mock authenticator preference and create/revoke nonfunctional tokens; it does not perform real account erasure, enrolment or recovery. |
| Operational and legacy routes | Staff support inbox, confirmation links and legacy security/token routes stay permission-gated Live flows. They are not cloned into the customer Test sandbox. |

The page inventory distinguishes reusable presentation, verified interactions,
and remaining differences. Do not interpret green fixture tests as
pixel-for-pixel equivalence across all screens or as proof of a deployment.


## Automatic replay reference update

Live opts destinations in or out through the authenticated, project-scoped
recovery API. Registration forwards the Boolean only after the same project
reports that the capability is included and available. Existing preferences,
execution status, the recovery window and the replay cap come from the backend.
The current Live backend supports recovery on a later successful receiver
delivery, one additional attempt, within 24 hours of a terminal receiver 5xx.
It does not implement scheduled sweeps or custom caps. A missing API or
uncommissioned project displays **Unavailable**; the UI does not change
entitlements, Go ownership, deployment flags, or replay worker behavior.

The isolated Test Mode implements the reference's on-recovery and scheduled
triggers, selectable caps of 3, 5, or 10, and its per-destination policy UI,
without changing the existing Flex/Team entitlement. Simulate recovery marks
only the selected mock receiver healthy. Run scheduled sweep advances the
mock clock by one minute and honors the retry backoff, cap, and failure
window. A local scheduled sweep also runs once a minute while Test Mode is open,
using only recorded mock outcomes. A successful simulated Studio delivery can also recover older eligible
failures for that same destination. Automatic attempts are appended to the
original delivery; they do not receive another ID, use credits, call an API,
or contact a receiver. Manual replay is separate.

## Test-first redesign verification

Jerome’s updated prototype is the visual source of truth. Browsing the dev
site before these changes showed all 17 Test sections, a public Support &
Docs jump in Live, two different headers, and distinct workspace, analytics,
delivery-detail and operations layouts. Live was checked both before project
creation and using a dedicated dev QA project. No real sends, paid checkouts,
account deletions, or third-party notifications are part of the audit.

| Area | Shared design and permitted difference |
| --- | --- |
| Header, rail, environment switch | One mobile/desktop top bar and action positioning; soft navigation opens the corresponding section. Test never prefetches Live. Real project authorization still runs only on an explicit Live navigation. |
| Overview, Analytics | Reference chart and telemetry panels. Live API reads and reporting windows remain real; Test uses saved simulations. Live timing is never inferred from fixture numbers. |
| Delivery Inspector and DLQ | Shared inspector toolbar, drawer tabs, queue table and recovery overview. Live retains paging, advanced server filters and group inspection. Payload/header/response search scopes are unavailable unless supported. |
| Sources and Destinations | Reference inventory controls and detail panels; shared destination General/Delivery/Health navigation. Existing credentials and routing/API enforcement remain intact. Unimplemented source updates are visible but disabled in Live. |
| Test Webhook Studio | Both review a signed test before dispatch; the Test receiver status is simulated. A real dispatch needs an independently authorized QA destination. |
| Routing & Transforms | Same local transform preview. Actual saved route conditions and transformations still use the existing Live API. The editor preview does not write configuration. |
| Alerts & Issues and Customer Portal | Reference channel cards, issue rows and activity styling; operational writes use existing permissions. Customer Portal renders Unavailable in both modes. |
| Support & Docs | Dashboard route and two-panel layout; public documentation is an explicit link. Test diagnostics and tickets are local simulations. |
| Projects, Workspace & Team | Shared project cards and workspace profile, invitations, member and pending-invite sections. Live roles/quotas use verified data; Test changes are local. |
| Settings, Account, Billing | Shared tabs, account profile layout, allowance and payment history panels. Live-only confirmation and permission details remain. Checkout and real security workflows are not simulated as if they executed. |

Run `node tests/dashboard-reference/check.mjs` for the shell and simulator
sweep. The loopback fixture exercises navigation, tabs, test events, replay,
project and receiver configuration, routing preview, alerts, account controls,
support and billing with a signed isolated session. It also checks the absence
of app API requests from Test actions. Separate workspace and account/billing
fixtures cover paired layouts and authorization. This evidence does not claim
an authenticated deployment of these changes or identical production data.

## Action-to-result parity

Use the Test workflow as the interaction contract: open, enter valid and
invalid input, cancel and reopen, confirm, check the resulting view, then
reload where the action is persistent. In a signed fixture, verify no write
before confirmation and exactly one write after confirmation. Run
`node tests/dashboard-project-create/check.mjs` for both project-creation
flows, including permission/capacity gates and the Live starter credential.

| Test action performed | Corresponding Live behavior |
| --- | --- |
| Provision a project; cancel a second draft; select the new project | Same modal and draft lifecycle. Live validates workspace access and capacity and shows the one-time starter key, if returned, before opening the new project. |
| Register, edit, pause, resume and inspect a receiver; cancel an unsaved receiver | Registration opens the same dialog, retains real URL/contract validation, and shows the result in the destination list. Unconfirmed writes are not retried automatically. |
| Send a simulated 503 and recover it; manually replay and inspect the new record | Signed Test Studio preserves review/confirmation. Live manual replay keeps its confirmation and shows the new event in the active Inspector drawer, leaving the original intact. Scheduled replay and receiver simulation are disabled in Live if unsupported. |
| Open, discard and submit a support ticket | Same input and explicit submission contract. Live reports the API reference; Test makes a locally persisted ticket without contacting Support. |
| Switch modes, reload, rename/delete Test projects, change Test policies | Mode switches do not reload the document; local configuration persists for the same signed Test scope. Live uses current authorized records, not restored Test data. |
| Edit team settings, exercise alert activity and allowances, configure mock billing and account options | Authorized Live edits stay on their real API routes. The fixture covers those paths without sending notifications or paying. Test uses local confirmations, no real emails or charges. |
