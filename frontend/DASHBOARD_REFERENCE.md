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
remain available, and Test Mode keeps the reference's dark palette. Testing uses the split-out reference screens, reserved
example URLs and in-memory mock data. The sandbox sends no API requests,
including for simulated replay, delivery, invitations, billing or portal
actions. The global live support widget is not mounted there. The only shared
credential check is validating the existing local session cookie at the route
boundary; no project or backend data is loaded for the sandbox.

The zero-project onboarding card is the same component in both modes. Test
Mode project setup, typed deletion and sample Flex purchases only change
in-memory data. In Live mode the onboarding card is rendered only when the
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
