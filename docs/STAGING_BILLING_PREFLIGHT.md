# Staging billing preflight

Billing changes being on `backend-dev` does not establish that the staging
application is running that revision, that the reviewed policy is enabled, or
that the workspace's existing contract changed.

From a reviewed application container on the staging VPS, first verify the
container and database are the intended staging instances. Run:

```sh
python manage.py preview_staging_billing
```

The command requires `api-dev.hookstride.com` in `DJANGO_ALLOWED_HOSTS`.
The only optional second host is `hookstride-dev.quarjoba.workers.dev`. No
other alias, wildcard, production host or local address is accepted. Staging
healthchecks dial loopback but send the API Host header. The command does not call
Paystack, change configuration, create reservations, reconcile payments,
or write to the database. It prints active offer amounts and a separate,
clearly labeled preview of the revised default offers; the preview is not a
checkout quote. It emits only a Paystack mode classification and an aggregate
count, never the key, record IDs, or references. Do not infer successful
provider verification from a `test_prefix_only` label.

## How to read the report

- `revised_sandbox_catalog_flag`: These defaults (Free 50,000; Team GHS 199
  for 250,000 units per 30 days; Flex GHS 30 for 25,000 credits) are not
  activated by merging code. The sandbox flag defaults off. Its startup
  guard requires canonical, isolated staging with no catalog override and a
  test-mode key or disabled checkout. Confirm the actual Paystack integration
  independently; a key prefix is not proof of provider mode.
- `catalog_source`: An explicit `BILLING_PLANS_JSON` wins on the existing
  catalog and blocks revised activation. The default project quota can have
  its own explicit override. Review intentional overrides before rollout;
  do not delete them automatically.
- `commercial_entitlements_flag`: Controls approved commercial caps and
  feature metadata independently of catalog prices. Individual features may
  still be disabled by their separate application flags.
- `unsnapshotted_unsettled_legacy_count`: A legacy reference can remain
  unresolved if `unsnapshotted_settlement_legacy_defaults_preserved` is true
  and the pre-switch application reports the exact built-in legacy offers.
  Keep the same independently verified Paystack test integration. A later
  provider-confirmed success still undergoes the original reference, amount,
  currency and legacy-default checks. Missing or unmatched payments remain
  unresolved. No existing records are reclassified or modified by this step.
  If that preservation check is false, resolve outstanding legacy references
  before exposing new checkout. Keep the historic refund checks separate and
  preserve existing Team periods, saved Free quotas and Flex balances.

Do not change a live integration's key to test mode while live references
are outstanding. Confirm the isolated test integration through Paystack
without exposing its secret; verify that the existing webhook/verification
path stays compatible. Use the reservation pause before a catalog change
while leaving verification available. Keep the production flags unchanged.
Only call the staged checkout verified after one isolated sandbox payment
confirms the exact amount and currency and repeating verification does not
grant more credits.

The authenticated staging Billing overview can expose an optional
`staging_catalog_preview` for the canonical, isolated dev application,
with disabled checkout or a test-prefix configuration. It is absent for a
live/unknown key, mixed/prod API host configuration, a configured catalog
override, or an already active revised catalog. A consumer must clearly label
it preview-only; selectable offers and charge quotes always come from the
separate unchanged `plans` field. There is no provider call in this preview.
