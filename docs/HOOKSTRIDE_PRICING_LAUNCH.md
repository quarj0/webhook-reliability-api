# Hookstride launch — pricing, billing and compliance

## Approved revised plans (all amounts in Ghana cedis; publish after release acceptance)

| Plan |  Price | Entitlement                                                             | Purchase                        |
| ---- | -----: | ----------------------------------------------------------------------- | ------------------------------- |
| Free |  GHS 0 | 50,000 new events/calendar month                                         | Automatic on workspace creation |
| Team | GHS 199 | 250,000 event units per paid 30-day period | Paystack checkout               |
| Flex | GHS 30 | 25,000 **prepaid** event credits; carry forward until consumed          | Paystack top-up                 |

New Team paid-period allowance resets only when a new paid **30-day period** begins; unused units expire. Existing legacy calendar-month contracts remain grandfathered. Free remains calendar-month based. Team automatic renewal is optional, disabled by default, and requires explicit consent plus a verified reusable Paystack card authorization. Flex is **prepaid usage-based**, with no automatic renewal. Eligible Flex credits can cover additional usage after Team units. See [the renewal runbook](TEAM_PREPAID_RENEWAL.md) for sandbox and deployment gates.

**Metering:** a new outbound event or manual replay consumes one unit; fan-out consumes one per destination. A distinct accepted incoming notification consumes one even if several or no destinations match. Idempotent duplicates and automatic retries consume zero additional units. Allowances are shared across a workspace, while payment records are project-specific. Paystack charges are verified via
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
- Compatibility deployments retain the current catalog and every existing
  `BILLING_PLANS_JSON` and workspace quota override.
  Only isolated development Compose can opt in using
  `HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=1` after the cutover checks below.
  With a Paystack key configured, the backend requires Paystack test mode;
  with checkout disabled, the revised catalog can be previewed offline.
- Configure `HOOKSTRIDE_SUPPORT_EMAIL` to a real, monitored inbox,
  plus `RESEND_API_KEY` and `AUTH_EMAIL_FROM`.
- Verify the support form sends, can be rate-limited and avoids exposing
  secrets. Do not publish a nonfunctional contact address.
- Validate payment replay/idempotency, rapid repeated top-ups and
  concurrent credit consumption against Postgres (not only SQLite).
- Leave the current Free quota override unchanged during compatibility
  deployment. Change it only during a verified sandbox cutover.
- Confirm real webhook payload retention and backups match the Privacy Policy.
- Review operator legal details, tax/VAT treatment, consumer protection,
  cross-border transfers and registration under Ghana Data Protection
  Act 843 before deploying public legal policies. The published copy is
  an operational baseline, not a legal-compliance certification.
- Ensure the frontend uses `https://hookstride.com` and backend
  callbacks/API use `https://api.hookstride.com`.
- A dev code merge is not commercial activation. Require manual Paystack
  sandbox tests and owner sign-off before switching commercial terms.

## Commercial activation gate — do not skip

Changing catalog amounts or quantities while checkout references are outstanding
can reject a valid old-price Team charge or apply the wrong Flex quantity.
Use a compatibility deployment first, explicitly retaining the old
`BILLING_PLANS_JSON` and old `CONTROL_DEFAULT_EVENT_QUOTA`. Set
`HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=1` across every API and billing worker
in the existing Compose application, including both slots during a rolling
deployment. Keep Paystack credentials and all verification/reconciliation
tasks enabled. Verify that both manual checkout paths and automatic renewal
reservations refuse new charges while existing references still verify.
Wait for any pre-pause requests to finish and reconcile all unresolved
old-catalog transactions with Paystack (including ambiguous or late results).
Do not switch until operator verification confirms no old checkout can still
settle; otherwise retain the old catalog. With reservations still paused,
enable the sandbox selector, remove the override only after verifying it no
longer serves old references, set the approved Free default, and validate the
catalog on every serving API and worker. Historical unsnapshotted references
are held for reconciliation when the selector is on, not settled using
revised terms. Reconcile them with the original catalog before enabling it. Match frontend copy and sandbox quote before
clearing the reservation pause. The sandbox selector is not live activation. This is an emergency/deployment guard, not a business
pricing setting; Ops live editing must eventually preserve checkout snapshots. Do not change a successful payment
record, purchased Team quota, or existing Flex balance. Existing consent is
price-bound; obtain new consent before charging the revised Team price.
An early Team extension with a different quota is unavailable until the
existing paid pass ends; same-quota early extensions remain supported.

Existing direct Free projects provisioned with the old 1,000 default require
an operator-reviewed update to 50,000. Inspect exact affected rows and
exclude intentionally custom quotas and manually provisioned projects; do not
rewrite paid projects, credits, usage counters or reservations. Verify the
actual allowance after activation, including already existing Free workspaces.

Use the existing resource configuration variables for the approved capacities.
Values are Free / Flex / Team, per project unless specified:
| Existing setting suffix | Free | Flex | Team |
| --- | ---: | ---: | ---: |
| ACTIVE_PROJECT_LIMIT (workspace) | 1 | 3 | 10 |
| ACTIVE_API_KEY_LIMIT | 3 | 10 | 25 |
| ACTIVE_DESTINATION_LIMIT | 3 | 10 | 25 |
| ACTIVE_SOURCE_LIMIT | 2 | 5 | 15 |
| ACTIVE_ROUTE_LIMIT | 5 | 25 | 100 |
| REFERENCE_BINDING_LIMIT | 100 | 1,000 | 10,000 |
| REGISTRATION_KEY_LIMIT | 1 | 3 | 10 |

The Free project limit is already enforced. Set the existing
HOOKSTRIDE_<PLAN>_<SUFFIX> environment values during verified activation.
Do not revoke existing resources that are above a new limit.
For configured optional transports use Slack plans flex,team and signed
custom notification plans team. Keep disabled until transport acceptance.
Do not enable or advertise notification packs without approved quantity,
price and limits. Do not advertise advanced feature restrictions that are
not yet enforced. Confirm existing billing/retention and capacity tests,
including public pricing and deployed backend agreement, before promotion.

## Reserved purchase compatibility

New manual and automatic event-plan checkout reservations snapshot the exact
trusted catalog amount, currency, billing kind and event quantity in the
existing BillingRecord. Settlement and refund reconciliation use those
reserved terms; a catalog edit cannot reprice the payment or enlarge its
credit grant. New renewal consent is bound to the purchased quota as well
as the price. Older consent is checked against the purchased quota preserved
at settlement or before expiry resets operational capacity. Already-expired
legacy rows without a trustworthy recorded quota require fresh consent.
An unresolved Team checkout prevents a new checkout with a different quota
on that subscription. An active Team pass still cannot be extended with a
different allowance until expiry. Unsnapshotted historical references
continue to require the compatibility cutover procedure above. Do not
guess historical quantities or backfill them from the new catalog.

## Credit implementation

Flex credits are stored in `ProjectSubscription.metadata.flex_credits`.
Payment settlement and event consumption serialize through the workspace lock; subscription credit changes are transactional. Paid credits cannot be created
by an unverified Paystack webhook. Existing subscriptions and API keys
are unchanged until customers buy new plans.

Unlike Team, Flex does not expire after 30 days; balances are preserved
until spent or account closure, consistent with the published Terms.
