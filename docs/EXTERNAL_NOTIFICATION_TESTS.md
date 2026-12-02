# External notification channel tests

The existing test action sends through the selected saved channel. Slack and
signed custom webhook tests consume one included slot and the existing
one-test-per-project UTC-hour reservation; they never spend paid overflow
credits. A durable test record captures the exact owner and channel revision.
A bounded periodic worker claims it once, rechecks owner/opt-in/entitlement,
and uses the existing restricted notification transport. Ambiguous failures
are not retried (Slack has no idempotency contract); a crashed claim is marked
exhausted after a minute. No event payload is used and no fallback email is
sent. Existing email tests retain their established behavior.
