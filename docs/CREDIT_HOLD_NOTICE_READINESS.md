# Credit-hold expiry notice readiness

This is one backend safety input, not activation of the credit buffer and
not a plan gate. It keeps the existing global sweep/notice lease fail-closed
when the notice provider's acceptance is not established.

- Notifier heartbeat alone is not evidence of provider acceptance. The
  worker requires a recent real successful send with a valid returned email
  receipt ID, for the exact configured sender and service credentials.
  Credential/sender or deployment signing-secret changes invalidate the keyed
  provider-identity MAC. Stale proof, known systemic outage and a stopped
  worker do not advertise readiness. It never claims inbox delivery.
- Network or unreadable success responses, 401/403/408/429, and provider
  5xx invalidate the observation and stop the remainder of that batch from
  using its retry budget. A single recipient validation failure is not a
  provider-wide outage. Delayed older results cannot override more recent
  provider evidence.
- Authorized existing expiry notices still retry and get the same provider
  key per notice and verified recipient. Retained retries stop safely before
  the provider's 24-hour deduplication window; a newly attempted old notice
  receives a fresh, bounded first-attempt timestamp. A returned ID is required
  before the outbox marks provider acceptance. No payloads, owner details or
  provider IDs are added to the global health record.
- A later successfully accepted notice automatically clears the provider
  fence. An empty queue cannot supply proof; commissioning an idle stack
  or one with all retries exhausted still requires separately approved,
  provider-accepted controlled evidence. An existing opt-in test alert or first-attempt failure email
  with a valid provider receipt can supply that evidence independently of
  the worker heartbeat. Config sync compares the persisted worker and
  provider identities without accessing the provider credential. No test or diagnostic mail is sent
  by this change. Positive evidence expires after 24 hours, and heartbeat
  after three minutes. The separate Go fleet/fair-admission, capacity, debt
  and scrub checks still govern any activation.
- Existing funded traffic, reconciliations and expiry scrubs continue when
  notice health is unavailable. The runtime stays at its existing admission
  contract version; this draft grants no customer exception and changes no
  prices or commercial entitlement.

Provider receipt and idempotency behavior:
[Resend's idempotency contract](https://resend.com/changelog/idempotency-keys).
