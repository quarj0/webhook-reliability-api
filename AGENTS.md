# Review guidance for Hookstride

This is a multi-tenant SaaS handling attacker-controlled inbound webhooks and
dispatching HTTP requests from worker processes. Prioritize correctness,
security and backwards compatibility over superficial formatting changes.

## Security invariants

- All external incoming events must have an authentic provider-specific raw
  payload signature before they are parsed, recorded, metered or forwarded.
- Every source, route, reference, destination and history read/write must be
  scoped to the authenticated project or server-session membership.
- Do not trust unverified headers or attacker-selected payload metadata to
  decide tenant or destination ownership. Trusted references must be registered
  by an authenticated backend before the event.
- Credential material must never appear in GET/list responses, logs, templates,
  migrations or plaintext persistent fields. Encryption key must come from
  deployment secrets, not from version control.
- Concurrent duplicate events must not generate duplicate delivery fan-out or
  double-charge quotas. Replay receipts must outlive payload retention.
- Outbound deliveries must prevent SSRF, including redirects, private/metadata
  destinations, DNS-rebinding and proxy bypass. Production inbound activation
  requires network-enforced egress filtering.
- Verify behavior under malformed/oversized JSON, partial broker failure,
  invalid/expired HMACs, payload collision, quota exhaustion and failed
  receiver response bodies.
- Existing `/docs/`, `/app/`, the outbound API and the current Docker Compose
  deployment must remain functional. Do not reintroduce Swagger or any
  public schema route.
- Beginner onboarding should remain: destination → source → copy one URL.
  Advanced routing options must not be required for a single receiver.

## Release gate

The inbound gateway stays disabled by default. Security review should examine
`docs/SECURITY_REVIEW_INBOUND.md` and require a real Python 3.14.6 test run,
lockfile validation, Docker build, staging delivery test, and egress/WAF
validation before a public rollout.

Flag genuine security and high-impact correctness issues, with file/line
locations and realistic exploit conditions. Distinguish confirmed problems
from risks requiring environment validation.

## Standing product direction and critique-driven work

Hookstride is a **provider-neutral webhook reliability service**, not a payments-only
product or a full enterprise inbound event gateway. Keep its focused API, CLI and
dashboard approachable. The main value is dependable outbound event delivery:
HMAC-signed deliveries, retries, tracking, idempotency and replay. Basic inbound
verification/routing is secondary. Customer applications retain business logic.

### Strengths to preserve

- Simple integration and onboarding, clean dashboard and CLI, and an accessible
  free entry tier. The current commercial positioning is prepaid plans in GHS;
  check the published billing policy and implemented metering before making
  promises about allowances, overages, recurring charges or refunds.
- Useful for SaaS, internal services, notifications, commerce and operations.
- Preserve existing production dashboard patterns and mobile usability. Add
  capabilities without unnecessary redesign, excessive cards or visual clutter.

### Known limitations to address, not obscure

- Advanced transformations, event filtering/routing and deep observability are
  less extensive than in specialist gateways such as Hookdeck.
- Newer product with less operational history, a smaller community and fewer
  integrations/tools. Currently cloud-only; do not imply self-hosting exists.
- Some complex pipeline, fan-out and enterprise/high-scale use cases require
  explicit validation. Do **not** claim fan-out is entirely absent: verify the
  existing one-to-many delivery modes, including shared payloads and separately
  routed event/payload cases, before describing exact support or gaps.

### Improvement priorities (in order of safety and impact)

1. Reliability and proof: retries/backoff, idempotent ingestion, duplicate
   protection, replay, failure/recovery behavior, egress and tenant isolation.
2. Test and improve supported routing, event matching, fan-out and useful
   diagnostics. Add complexity only when a concrete use case requires it.
3. Clear delivery activity, errors, status, logs and observability while keeping
   the existing production dashboard compact and responsive.
4. CLI and onboarding: easy install, correct version/help, usable local testing,
   accurate docs and copyable project/source identifiers.
5. Helpful Support with persistent, recoverable chat and authorized project/source
   disambiguation. It may read masked key metadata and permitted billing records,
   and perform supported project, destination, source and route writes **only after
   preview plus explicit confirmation**, with tenant/role checks. It must not
   create, delete, rotate or reveal keys/secrets, change MFA/security controls,
   or perform billing/payment/refund operations. Credential generation as part of
   approved receiver onboarding stays in a first-party one-time modal, never AI chat.
6. Security, performance and product maturity: tests, Codex review, dependency
   checks, dev-account smoke tests and measured operational evidence.

Treat these as product priorities, **not as a statement that all features or
claims are already verified**. Pricing changes are being handled separately.
Avoid reopening WebSockets work unless requested. Work on the development
branches, preserve production/main, verify the *current commit's* CI and reviews,
then run authenticated development smoke tests before any production promotion.
For the detailed dev checklist, see `docs/DEV_LOCAL_CRITIQUE_QA.md` on
`backend-dev` when available.
