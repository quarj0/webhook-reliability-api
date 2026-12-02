# Webhook migration-history reconciliation

The production branch contains `0008_event_delivery_publish_after` and
`0009_delivery_attempt_timing`; development contains
`0008_delivery_attempt_timing` through `0011_usagemonthly_go_events_ingested`.

Both timing migrations have identical state operations. Retain both historical
names so neither environment needs fake migration records, schema drops, or
a manual data rewrite. Their shared, frozen AddField operation adds missing
columns or validates the compatible nullable integer columns already present.
The converging migration depends on both histories.

The shared timing additions deliberately cannot be reversed independently.
A forward rollback of application code is preferred; database restore is a
separate controlled operation. Do not run this against production until the
combined backend candidate has passed the migration and runtime checks.
The delivery-publish field is imported here for schema compatibility; the
production recovery implementation must still be reconciled in the full
release integration.
