# Alert delivery acceptance (review-only)

This patch is stacked directly on the Go recovery occurrence and scoped issue
authority work in #1175. It makes no channel, plan, pricing, external provider,
or deployment decision. It does not implement the separately drafted Release 3
incident schedule/dispatch, backlog-window measurement, quota-observation
adapter, or change the dashboard.

Legacy single-channel terminal-failure claims now repeat exact current project,
verified owner/recipient, opt-in, channel revision, Go authority and issue
checks immediately before provider I/O. A stale claim with an expired lease
cannot send; an expired claim may be reclaimed. Only the same still-current
claim can be suppressed or finalized. No DB lock spans network I/O. As with
the existing recovery and fanout paths, revocation cannot retract an HTTP
request already sent.

A Resend success status must include a nonzero UUID receipt before a
failure/recovery notification is marked sent. The existing test-email task
also checks that receipt but does not invent an externally delivered status;
its API still returns 202 queued, not delivery confirmation. A malformed 2xx
is uncertain and retried with the same original idempotency key. To prevent
retries after the provider's 24-hour deduplication window, an already attempted
legacy or fanout email older than 23 hours (conservatively measured from the
original reservation) is exhausted. Other channels can finish independently.
A successful notification means provider/receiver HTTP acceptance, not a
guarantee that a human has received or read the message.

`tests/test_alert_provider_tls.py` constructs ephemeral test-only certificates
and a local CONNECT endpoint that cannot access the external network.
Production channel configuration, worker, HMAC signing and actual async HTTPS
transport are exercised for Slack, Discord, Teams, PagerDuty, and custom webhooks.
The fixed Resend email request is redirected **only by the fixture** through
that same isolated TLS endpoint. The test checks all six channels, a 429,
503, and 302 (no redirect following), an unconfirmed email receipt, stable
retry identity, one logical notification reservation, per-channel outcomes,
and no event payload, receiver URL or credentials in exposed activity.
Resend, Slack, Discord, Teams and PagerDuty were not contacted.
The real external provider account configuration, DNS, actual production egress
proxy, and delivery/inbox confirmation still require separately authorized
commissioning. No real recipient or credentials are needed to run the fixture.

The independent paired Go recovery wire test exercises the actual Go private
receipt through a signed local TLS receiver, then the Django consumer and
synthetic notification transport. Its malformed email receipt and webhook
503 are retried independently, preserving their original logical IDs.
