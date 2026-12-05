# Staging billing preflight

Billing changes being on `backend-dev` does not establish that the staging
application is running that revision, that the reviewed policy is enabled, or
that the workspace's existing contract changed.

From a reviewed application container on the staging VPS, first verify the
container and database are the intended staging instances. Run:

```sh
python manage.py preview_staging_billing
```

The command requires the exact staging API hostname. It does not call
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
  guard allows disabled checkout or a test-mode key and rejects live keys.
- `catalog_source`: An explicit `BILLING_PLANS_JSON` wins over the defaults,
  including when the sandbox flag is on. The default project quota can have
  its own explicit override. Review intentional overrides before rollout;
  do not delete them automatically.
- `commercial_entitlements_flag`: Controls approved commercial caps and
  feature metadata independently of catalog prices. Individual features may
  still be disabled by their separate application flags.
- `unsnapshotted_unsettled_legacy_count`: If nonzero, resolve outstanding
  legacy references using the original provider integration and catalog
  before exposing new checkout. Preserve existing Team periods and the
  quotas they were sold with, and preserve each existing Flex balance.
  Never reinterpret an older pending payment using changed offer amounts.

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
