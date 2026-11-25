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

## Codex review findings

Check Codex review threads before merging. Address each finding and verify the
fix, or record evidence supporting a dismissal. Resolve the thread after the
verified change or evidence is available, then check again at merge time.
