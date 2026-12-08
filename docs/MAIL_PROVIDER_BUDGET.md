# Protect the sign-in email budget

The reservation primitive is deliberately not called by any sender. Do not
activate it until every application send using the same provider account has
an identified path: authentication, verification, invitations, support,
delivery alerts, alert tests, billing notices, admin tools and environment
sharing. Account-wide traffic sent elsewhere and inbound provider usage can
also consume capacity. Use Resend account usage data and alert operators
before exhausting either window; do not estimate the remaining provider
quota solely from local counters.

A recipient is the capacity unit, not an API request. Resolve the provider's
actual daily and monthly reset boundaries, provision real caps and sign-in
headroom internally, and account for usage already incurred in each window
before enabling. No customer plan cap or pack price derives from these caps.
Prefer isolated provider accounts for environments if they currently share
quota. A single database is required for this guard to cover all processes
in a scope. A separate database must not share the same live mailbox budget
without its own cross-environment coordination. Scope is an account alias,
never a key, sender address, recipient or other secret.

Integrate the guard at send time. Sign-in and critical account recovery may
use the reserve; invitations, support, tests and alerts initially use the
lower-priority lane. Keep the existing owner-controlled product meter and
credit ledger independent. Defer email when the lower lane is full;
retries must not consume more customer credits. Avoid stale alert bursts when
a window resets; expire/coalesce stale alerts and offer non-email channels.
One external send is authorized only on NEW. Preserve the reservation on
timeouts; ALREADY_RESERVED is not authorization to resend. Future retry
handling must reuse a provider idempotency key within the provider guarantee
and explicitly reconcile across period boundaries. Define a bounded retention
policy only after defining the maximum retry and outbox retention horizon.

Resend product references:
- https://resend.com/pricing
- https://resend.com/changelog/account-usage-api
- https://resend.com/changelog/idempotency-keys
