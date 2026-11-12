# Hookstride development verification: product critiques and support actions

This checklist is for **isolated development and local testing**. Do not use production
projects, real customer deliveries, live payment transactions or production secrets.
Record the commit and test evidence before marking a case passed. A passing unit test
alone does not establish staging-delivery or performance behavior.

## Product critique coverage

| Area | Verify in local/development | Evidence needed |
| --- | --- | --- |
| Reliable outbound delivery | Accepted events, retry schedule/backoff, terminal failure and replay; no double dispatch/metering on identical idempotency keys | Event IDs, delivery attempt counts and receiver capture (redacted) |
| Fan-out and routing | One event/payload to multiple destinations; distinct event patterns/payloads routed to respective destinations | Route definitions and receiver captures; verify exact behavior before updating customer copy |
| Inbound verification | Stripe, Paystack, GitHub and custom HMAC with correct/incorrect signatures; failed signatures rejected *before* acceptance | Raw-body signature test results, no accepted event on failure |
| Secure delivery | HTTPS targets, blocked private/metadata addresses and redirect targets; verify restricted egress policy in staging | Security tests, staging network validation |
| Developer onboarding | Dashboard first-delivery path, copyable Project ID/Source ID, clear error states, correct docs links | Fresh local project walkthrough without internal runbooks |
| CLI and local development | CLI installation, installed version displayed, console usage errors keep session open; dev-only local forwarding | CLI tests, local receiver capture, docs parity |
| Observability | Compact dashboard activity, delivery details, failed status/HTTP codes, retention, replay and incident alerts | Browser tests and redacted event logs |
| Support experience | Persist and recover chat history, multiple-project/source disambiguation, numbered/UUID selection, outside-click close and responsive layout | Frontend browser tests, auth-scoped backend tests |
| Plans and billing clarity | Confirm allowance definition and refund criteria against published policy; do not claim successful-only usage or invent overages | Reviewed policy and test billing records; **do not change pricing here** |
| Competitive positioning | Provider-neutral reliability, focused onboarding, honest limits on integrations, transformations and advanced routing | Supported features only in public copy, reviewed against actual tested behavior |

## Support permissions to verify

- **Read:** authorized project details, destinations, incoming sources, event routes,
  diagnostics, plan status and **masked** API-key metadata. Workspace owners can also
  read their project's local billing records. Reading this information must not call a
  payment provider or reveal a signing secret, token digest, raw key or response body.
- **Confirm-to-write:** supported project administration (currently admin-authorized
  rename), incoming-source CRUD, event-route CRUD and destination CRUD. Each action
  must have an exact preview, explicit one-time confirmation, a time-limited approval
  and fresh authorization/object ownership checks at confirmation. Changes to retained
  delivery history are refused.
- **Never delegated to assisted actions:** create, delete, rotate, revoke or reveal
  API/control keys, signing secrets or recovery codes; MFA/security configuration;
  billing checkout, verification, refund execution or subscription changes. Users
  retain existing secure self-service flows. A refund ticket is a *human-review*
  workflow, not a payment operation, and must follow verified-payment policy.
- **Sensitive exception:** source/destination onboarding may automatically generate
  a one-time *delivery-signing* credential. This credential is presented only in the
  first-party acknowledgement modal and must never enter the AI conversation,
  logs or history. Creating a source/destination does not authorize general
  key/secret management.
- **Permission changes:** downgrade a member during preview/confirm, revoke
  membership mid-conversation, switch projects, use a foreign resource ID, retry
  a consumed approval and replay old chat history. All sensitive reads and writes
  must fail closed.
- **Other account actions:** inventory features not currently available in the
  assisted-actions UI (team, invitations, alerts, event replay, project creation,
  etc.) and require separate endpoint-specific authorization and regression tests
  before describing them as supported. Do not imply that arbitrary chat text
  authorizes an account change.

## Local regression checks

Run from a development checkout (not production):

```
uv run ruff check .
uv run pytest -q tests/test_support_system.py tests/test_failure_alerts.py
uv run pytest -q tests/test_local_forwarding.py tests/test_local_forwarding_schema.py
uv run pytest -q tests/test_delivery_window_metrics.py
uv run pytest -q
```

For the CLI checkout, run its own verified test command in the CLI project
environment, then exercise console/version and local forwarding on a **dev-only**
receiver. Run the existing frontend unit/E2E suite on an isolated test server,
including mobile viewport. Do not relax credential/tenant checks to get a green build.

After code CI is green, verify deployment health, then conduct independent
authenticated dev-account smoke tests. Note any skipped tests and blockers
explicitly. Never mark production readiness from repository checks alone.
