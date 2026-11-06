# Hookstride launch — pricing, billing and compliance

## Published plans (all amounts in Ghana cedis)

| Plan |  Price | Entitlement                                                             | Purchase                        |
| ---- | -----: | ----------------------------------------------------------------------- | ------------------------------- |
| Free |  GHS 0 | 1,000 new events/calendar month                                         | Automatic on workspace creation |
| Team | GHS 99 | 100,000 new events/calendar month while a 30-day prepaid pass is active | Paystack checkout               |
| Flex | GHS 30 | 10,000 **prepaid** event credits; carry forward until consumed          | Paystack top-up                 |

The Team window is **30 days**, while usage counters reset by **calendar month**.
No automatic recurring charges are performed by these direct plans. Flex is
**prepaid usage-based**; no credit means no new billable event intake.

**Metering:** each new event consumes 1 unit; idempotent duplicate attempts
consume 0 additional units; automatic delivery retries consume 0; manual
replays create new events and consume 1. Paystack charges are verified via
the signed callback AND a server-side Paystack transaction lookup before a
plan is activated or credits granted. Payments are idempotent.

**Operations:** review actual processing, network egress, Redis and storage
costs before approving these launch prices. Paystack publishes a Ghana fee
of 1.95% per transaction (https://paystack.com/gh/pricing).
Free/Team plan values are non-secret settings in `config/settings.py`.

## Release configuration and checks

- Configure `PAYSTACK_SECRET_KEY` in the existing Coolify app, not Git.
- Register `https://api.hookstride.com/billing/webhooks/paystack/`
  in Paystack; verify its events and amount/currency/ref checks in sandbox.
- **Clear legacy `BILLING_PLANS_JSON`** in Coolify to use the new settings
  catalog. An existing non-empty override takes precedence for compatibility.
- Configure `HOOKSTRIDE_SUPPORT_EMAIL` to a real, monitored inbox,
  plus `RESEND_API_KEY` and `AUTH_EMAIL_FROM`.
- Verify the support form sends, can be rate-limited and avoids exposing
  secrets. Do not publish a nonfunctional contact address.
- Validate payment replay/idempotency, rapid repeated top-ups and
  concurrent credit consumption against Postgres (not only SQLite).
- Set `CONTROL_DEFAULT_EVENT_QUOTA=1000` or remove the override to match
  published Free pricing.
- Confirm real webhook payload retention and backups match the Privacy Policy.
- Review operator legal details, tax/VAT treatment, consumer protection,
  cross-border transfers and registration under Ghana Data Protection
  Act 843 before deploying public legal policies. The published copy is
  an operational baseline, not a legal-compliance certification.
- Ensure the frontend uses `https://hookstride.com` and backend
  callbacks/API use `https://api.hookstride.com`.
- Do not merge or deploy without local `scripts/validate-local.sh`, manual
  Paystack sandbox tests and owner sign-off.

## Credit implementation

Flex credits are stored in `ProjectSubscription.metadata.flex_credits`.
Webhook settlement locks the subscription; event ingestion locks the same
subscription before decrementing a credit. Paid credits cannot be created
by an unverified Paystack webhook. Existing subscriptions and API keys
are unchanged until customers buy new plans.

Unlike Team, Flex does not expire after 30 days; balances are preserved
until spent or account closure, consistent with the published Terms.
