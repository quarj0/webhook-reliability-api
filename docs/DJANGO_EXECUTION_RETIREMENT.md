# Retiring Django webhook execution

The previous application revision is backend-dev merge 0f45155ee4a76468ceac1beff656de5b5a621ca9.
This change removes executable paths. It performs no data conversion or activation.

## Before rollout

1. Inventory all active projects, providers, routing modes, clients and subscribed receiver contracts. Verify Go accepts their exact signed fixtures and publishes the required v2 routes at the intended public origin. Do not route unsupported providers to an unverified replacement. There is no direct v2 registration-key endpoint. Use authenticated reference bindings where supported.
2. Freeze new Django admissions on the old version. Keep its workers and recovery process running until every workspace has zero pending, delivering, unknown and leased items as measured by apps/events/django_admission.py. Include broker ready, reserved and delayed tasks. Stop if any remain. A new Celery worker cannot consume the retired tasks.
3. Reconcile acceptance receipts, retained deduplication hashes, pending and terminal IDs, and workspace accounting with the existing Go commissioning process. Confirm current ownership before routing traffic. Save a restorable DB snapshot and previous image digests. No table drops or migration changes are included.
4. Stop the old delivery consumers and explicitly decommission any orphaned delivery-recovery service. Preserve Celery for control tasks, billing, notifications and retention. Check the bound worker inventory before using the updated rollout scripts.
5. Verify the Go handler identity, signed ingress, outbound acceptance, fan-out, replay, retries and receipt accounting with controlled receivers. Verify Django returns 404 at retired paths on both URL configurations. Verify control history, membership, billing callbacks and configuration sync. Never redirect signed POSTs across runtimes.

## Compatibility and rollback

Go owns /api/v2/events/ and /ingest/v2/. Preserve the existing /go prefix on explicitly configured Go pilot origins. RapidAPI execution, console and support sends, and Django single and bulk replay have no Django fallback. The dashboard replay actions were removed. Use the authorized Go replay API. Historical rows and migrations remain for reconciliation, read-only control history and retention.

If acceptance fails before handoff, retain the previous stack and ownership. After handoff, pause affected admissions and keep the Go outbox intact. Reconcile accepted IDs before changing ownership. Restoring an old control-plane image alone does not authorize a second sender. Do not start legacy consumers against outstanding Go work.

## Test boundaries

The old Python worker, signed receiver and queue-specific tests are retired with their implementations. Their historical versions remain in the baseline commit. The Django suite now checks route and task absence, tenant-scoped history, configuration and retained receipts. Local forwarding tests inject already verified messages into the isolated preview queue. They do not demonstrate a live Go-to-preview bridge. Run Go public_v2, inbound, delivery_worker, delivery_retry, delivery_outage, replay, dead_letter, workspace_budget and crash suites with disposable PostgreSQL before activation. Unit-only passes cannot establish operational parity.
