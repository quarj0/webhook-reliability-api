# Hookstride release-readiness and multi-application acceptance plan

Historical planning snapshot (2026-11-03). Some development features have
since merged into `main`; see [the 2026-11-10 audit](RELIABILITY_AUDIT_2026_11_10.md)
for the current source assessment. The external acceptance and launch gates
below still require deployment evidence.

Status: **development validation, not unrestricted public-production approval**.
Last reviewed: 2026-11-03. Source of truth for features is the current backend
and frontend development branches; the production `main` branch is unchanged.

## What can currently be recommended

Hookstride is an asynchronous, at-least-once **signed HTTP webhook delivery**
service for application-generated events. The core API accepts a project-scoped
event and destination UUID; the delivery worker persists attempts, retries
eligible failures, and records outcomes. A receiver must authenticate the
signature and handle duplicate or delayed deliveries.

A separately enabled incoming gateway can verify Stripe, GitHub, Paystack or
custom HMAC webhooks and route them to project-owned destinations. It is not a
native Slack app, MQTT broker, email provider, push notification service,
collaborative data store, or full event-streaming platform.

Avoid marketing words such as **exactly once**, **instant delivery**,
**guaranteed delivery**, **unlimited application integrations**, **native MQTT**,
or **official Slack integration**. Do not claim load capacity or an SLA without
measurements and an express agreement.

## Automated coverage — executed by CI

The backend application-compatibility suite (`tests/test_application_compatibility.py`)
uses the **real event creation API and real Celery delivery implementation** with
deterministic simulated HTTPS receivers. It checks six domains through the same
authenticated, signed delivery contract:

| Category          | Sample event              | Backend behavior exercised                        |
| ----------------- | ------------------------- | ------------------------------------------------- |
| Collaboration     | `task.updated`            | Accept, sign, deliver, inspect payload            |
| IoT gateway       | `sensor.temperature.high` | Accept HTTPS gateway event                        |
| Notifications     | `notification.requested`  | Deliver to downstream notification worker         |
| AI automation     | `document.processed`      | Deliver asynchronous workflow trigger             |
| Logistics         | `vehicle.arrived`         | Deliver to tracking receiver                      |
| Identity workflow | `verification.completed`  | Deliver minimal status, no personal document data |

The suite verifies HTTP authentication, delivery status, body and header
consistency, HMAC-SHA256 signatures, HTTPS proxy routing, refusal to follow
redirects, correct event idempotency, usage count, and cross-project isolation.
Separate tests cover provider signature checks, inbound deduplication,
fan-out, retry/backoff, bounded response bodies, secret encryption, insecure
URL rejection, and private-network egress denial.

**Important limit:** simulated receivers are not real third-party applications.
These automated checks cannot prove Slack, Resend, a physical sensor, Paystack
live mode, or any independent user application is integrated end-to-end.

Frontend checks on `frontend-dev` include typechecking, a Next.js build,
Vinext build, desktop/mobile browser smoke tests, and the copy guard
(`frontend/scripts/audit-copy.mjs`). The copy guard scans all application
page/layout modules and shared components for selected obsolete phrases.
It does not replace a human editorial or legal review.

## Staging pilot: real HTTPS delivery without production side effects

1. Create a **separate staging project**, staging API key, and disposable HTTPS
   destination that stores synthetic deliveries without triggering customer
   notifications, payments, or any other business operation.
2. Ensure the receiver verifies Hookstride's raw-body timestamped HMAC
   signature and stores the event ID under a unique constraint before 2xx.
3. Verify `backend-dev` is running the latest reviewed commit and that Squid
   is healthy. Keep the worker isolated from unrestricted Internet egress.
4. From a trusted terminal, inspect the test scenarios without making requests:

   ```bash
   python scripts/hookstride_app_pilot.py
   ```

5. For a controlled pilot, set these variables locally in a secure shell.
   Never paste the API key in chat, browser code, or logs:

   ```bash
   export HOOKSTRIDE_API_URL=https://api-dev.hookstride.com
   export HOOKSTRIDE_API_KEY='<staging-project-key>'
   export HOOKSTRIDE_TEST_ENDPOINT_ID='<uuid-of-test-destination>'
   export HOOKSTRIDE_TEST_ENDPOINT_URL='https://your-staging-test-receiver.example/hooks'
   python scripts/hookstride_app_pilot.py --scenario collaboration \
     --execute --confirm-test-receiver --max-wait 120
   ```

6. Repeat with the `iot`, `notifications`, `automation`, `logistics`,
   and `identity` scenarios, or use `--scenario all` with a **single generic
   test receiver**. The script checks that the API accepts each event,
   idempotent repetition returns the same event ID, and final event status
   becomes `delivered`. It refuses redirects that could leak bearer tokens.

7. Verify the _receiving application_ actually accepted and verified the
   signature and stored each expected event exactly once. The pilot script
   can only see Hookstride's reported status; it cannot verify downstream
   business state. Record UTC timestamps, event IDs, status, attempts,
   payload hashes, and any receiver errors—**not secrets or customer PII**.

The test script will not execute unless given both `--execute` and
`--confirm-test-receiver`. It refuses an unexpected receiver URL and
requires a URL labelled test/sandbox/staging.

## Independent application pilots to run next

| Pilot                       | Producer                                      | Destination                           | Special verification                                                  |
| --------------------------- | --------------------------------------------- | ------------------------------------- | --------------------------------------------------------------------- |
| Hostel or scheduling API    | Booking service's **staging** backend         | Staging receiver                      | Duplicate-safe scheduling update                                      |
| Marketplace / collaboration | Staging task or listing service               | Workflow adapter                      | Correct task/listing reference and tenant                             |
| Identity verification       | Synthetic verification event                  | Restricted backend                    | No ID numbers, scans or biometrics in payload                         |
| IoT gateway                 | HTTPS firmware gateway / MQTT-to-HTTP adapter | Monitoring service                    | Signature generation, clock skew, intermittent connectivity           |
| Notifications               | Chat/messaging backend                        | Sandbox email/push worker             | No real outbound messages; dedupe                                     |
| GitHub incoming             | Test repository's webhook sender              | Verified inbound source + destination | GitHub signed payload, route, replay and header rules                 |
| Slack-like collaboration    | Task service                                  | Your own Slack API adapter            | Adapter authorization, Slack rate limits, no implied native connector |

### Existing Lodvex receiver: strongest immediate real-application candidate

Read-only source inspection confirms `quarj0/hostel_management` already contains
a dedicated Hookstride receiver at `common/hookstride.py`, tests at
`common/tests/test_hookstride_receiver.py`, and setup guidance at
`docs/hookstride-receiver.md`. The receiver validates the same `v1=`
HMAC-SHA256(timestamp + `.` + raw body) delivery signature and checks
`X-Webhook-Id` and `X-Webhook-Event` against the signed JSON. It durably
persists duplicate-safe receipts. Its current code **does not** mutate
bookings or initiate payment actions.

This is strong **source-level interoperability evidence**, not proof that a
public URL, its secrets, worker deployment, or receiver database are correctly
configured right now. An authorized synthetic live delivery, its Hookstride
`delivered` status, and the corresponding Lodvex admin receipt are still
required. Use the repository's existing runbook for its exact endpoint and
instructions; keep any API/destination keys private.

These **are pilot targets**, not confirmed completed live integrations.
Use synthetic data in dedicated sandboxes. Run one pilot at a time and log
its outcome before recommending the integration pattern to others.

## Failure and security acceptance gates

Run and document these against staging with controlled receivers:

- Correct signature accepted; missing, altered or stale signed payload rejected.
- Idempotent duplicate submission returns the original event; conflicting
  reuse of the same key is rejected without charging again.
- Receiver 200/202 succeeds only after durable acceptance; 400 fails
  terminally; 429 and 503 retry according to policy.
- Receiver downtime, delayed responses, invalid TLS, redirect, DNS rebinding,
  and private/metadata IP destinations cannot cause unsafe network access.
- Events, routes, references, API keys and billing records remain scoped to
  the correct project; unauthorized cross-tenant access is rejected.
- Revocation and rotation invalidate old credentials as documented.
- Retry and replay cause no duplicate downstream business processing.
- Large or malformed payloads and rate limits behave predictably.
- Verify logs and response previews do not disclose credentials or regulated
  customer content. Configure retention and incident-response procedures.
- Measure latency, throughput, outage recovery, and observed delivery success
  at realistic volumes before claiming a performance guarantee.
- Test recoverability: restore backups in a staging environment, check worker
  crash/reconcile behavior, and confirm observability and alerting.

## Editorial and commercial-launch gates

The current wording pass covered the public site, sign-in/MFA, documentation,
support, legal pages, dashboard, projects, destinations, incoming sources,
delivery, activity, billing, security, and team management. Avoid confusing
incoming sources with outgoing destinations; explain at-least-once delivery and
the receiver's responsibilities in every quickstart.

**Not yet settled by an editorial change:**

- Verify the actual operating legal entity, jurisdiction, dispute procedure,
  commercial refund terms, privacy contact, international processor list,
  and retention schedule with the business owner and qualified advisers.
  Do not invent legal facts or silently remove the Terms/Privacy launch notes.
- Confirm that public Free/Team/Flex prices match the deployed backend plan
  catalog; a `BILLING_PLANS_JSON` override can change server pricing.
- Verify the support form and a staffed inbox/escalation path in staging.
- Complete an independent security review, especially incoming provider
  credentials, egress isolation, cross-tenant authorization, and recovery.
- Test actual third-party integrations (not only mocked receivers) and document
  setup steps, unsupported capabilities, and incident procedures.
- Establish any promised reliability/availability SLA from measured results.

**Recommendation gate:** invite limited technical beta users for the core
outgoing HTTPS webhook API after staging verification; do **not** market Hookstride
as universally production-certified or suitable for safety-critical IoT
control, real-time collaboration, regulated personal-data processing, or
unreviewed high-trust provider-credential custody.

No automatic production merge or deployment is authorized by this report.

### Complete API v1 route retirement (review-only)

Existing `HOOKSTRIDE_LEGACY_WEBHOOK_API_ENABLED=0` now unmounts the legacy
webhook routes and the v1 public billing-catalog alias in Django, and both direct
and `/go` v1 API/ingress spellings in Go, including old private aliases. Existing
`HOOKSTRIDE_CONTROL_V1_COMPAT_ENABLED=0` unmounts the Django control v1 routes.
All v2 public, control and exact internal v2 authorities keep their existing
handlers, authorization and admission budgets. No credentialed request is
redirected. The Go configuration rejects invalid explicit compatibility values.

This is a retirement mechanism, not approval to switch it on in a running
environment. The compatibility defaults remain unchanged in this review draft.
Before a coordinated retirement: verify all deployed clients, signed provider
callbacks, SDKs/CLI, private Go callers and the public billing catalog have moved
to canonical v2; verify old-client usage, signed acceptance, tenant/role scope,
receipt/usage reconciliation, and zero outstanding Django delivery ownership
or leased work. Both Django and Go images and the verified edge routing must be
compatible before retiring any alias. The existing dedicated mTLS listener only
exposes v2 writes regardless of the shared compatibility setting. Health and
unversioned provider payment callbacks are separate operational contracts.
