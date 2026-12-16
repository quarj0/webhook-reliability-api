# Replacement dashboard: backend implementation contract

Status: frontend-first draft. No existing backend URL or database model is assumed. The UI is a local preview, not an authenticated production service.

## Core invariants
- Every request is authorized server-side against the authenticated account/workspace, explicit environment, project, membership and permission. Never trust a client-selected project or plan. Return an appropriate not-found or forbidden response without leaking other tenants.
- Testing and Production have separate persisted project namespaces, credentials, usage counters, resources, events, routing, alerts and billing state. Create/update/delete must be transactional and environment-qualified; project deletion removes owned resources only. Account identity and environment membership must be explicitly designed before connecting a real login.
- Production starts empty until real data arrives. Testing uses the same domain operations but isolated test processing and credentials. Browser storage is preview-only and must not be the real source of truth.
- Mutation operations use idempotency where applicable, optimistic concurrency/revisions where editing config, structured field errors, stable resource IDs and timestamped audit records. Paginate large inventories and logs with stable cursors.

## Domain operations and UI response requirements
| Domain | Required operations / results |
| --- | --- |
| Projects | list, create, rename if offered, select, delete with slug confirmation; counts, status, provisioning and usage; no project onboarding |
| Workspace and account | profile and workspace name update; memberships/invitations with role checks; verified email change challenge with rate limits and single-use codes; session revoke; MFA enrollment/recovery; typed account deletion and logout; no simulated verification bypass |
| API keys | create(name, scopes, expiry); list metadata only; rotate/revoke with authorization; return secret exactly once on create or rotate, never log or persist plaintext API keys in browser |
| Sources | CRUD, provider signing/verification configuration and deduplication; state, ingestion URL, accepted volume, connections; server-side filtering, sorting, pagination |
| Destinations | CRUD, pause/resume, HTTPS/SSRF validation, secret rotation/reveal with authorization, delivery health/rate limits/queue state, configurable replay policy |
| Connections | create/update/delete(source ID, destination ID, event filters, conditions, output mapping, contract mode); same-environment references; validate safe bounded rule AST and mapping; revisioned delivery contract |
| Delivery Inspector | query by event ID/type, payload, permitted headers, HTTP class, source, destination; stable pagination; attempt history, timing, redacted payloads and response excerpts; export under retention rules |
| Test Studio | isolated synthetic event ingestion with configurable test outcomes; no production dispatch from simulation; response contains real test event/attempt identifier |
| Replay/DLQ | manual and eligible bulk replay, durable auto-replay on recovery/schedule with caps/window; per-attempt receipt; no double-credit accounting; enforce entitlement, health, backoff, idempotency and concurrency server-side |
| Overview | real counts, telemetry time window/buckets, destination summaries, live stream with resume cursor; do not substitute seeded metrics |
| Portal | Testing preview/session management, merchant endpoint/subscriptions, secure expiring session tokens, project scope; preserve existing exact Production unavailable state until explicitly enabled |
| Alerts | channel CRUD, failure/recovery subscriptions, mute, pause, resume, test result, grouped incident lifecycle, notification delivery attempts; masked targets and no plaintext integration secrets in lists |
| Billing | authoritative plan and entitlement catalog, account/environment usage, balance, versioned quote, payment intent/checkout and webhook-confirmed settlement, invoice history; test payments never alter production balances |
| Support | create/list/read/update ticket, project association, status and access; AI diagnostic results grounded in redacted authorized data |

## Required backend integration gates
The retired frontend PR #448 has two unresolved historical P1 contract findings. Resolve their actual backend requirements before a production promotion:
1. Billing overview must provide an authoritative quote-verification state and usable quote/checkout contract. Do not infer eligibility from missing fields; do not silently disable all Flex/Team checkout. Verify available plan, currency, quantity, quote expiry and price revision server-side; settlement is payment-provider verified, never the result of a client button.
2. Failure alerts must provide authoritative per-channel entitlement and editable/test capability in the project snapshot. Owners must be able to pause an existing enabled policy even after entitlement changes; enable/resume/test operations require permission and eligibility. Missing entitlement is an explicit contract error, not a permanent silent lockout.

The preview uses supplied historic prices and provisional entitlements; the separate commercial billing work is authoritative when connected. No new price changes are proposed here.

## Future explicit project promotion
Not implemented. Promotion must copy an explicitly selected, validated configuration snapshot into a new Production project, remap IDs, reissue ingestion URLs and credentials, review destination endpoints and alerts, and require confirmation. Never copy historical events, attempts, usage, invoices, test credits, API secrets, HMAC secrets, integration credentials or environment-specific auth. Reject invalid/missing references, enforce plan limits and preserve source project state.

### Administration clarification
Project summaries must return counts derived from actual inventory, including active non-expired API keys. Workspace member role changes and pending invitation cancellation are environment-scoped, permission-checked, and audited. Protect the workspace owner from demotion or removal through ordinary member operations.
