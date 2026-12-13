# Platform limits and billing verification

This reference describes repository behavior, not a production configuration receipt. The baseline for this audit is main commit `15fc9083641e55248b29fe8b8ac93362abdb2e83`. Environment overrides, existing grants, provider-specific limits and the actually serving deployment can differ. Do not use this document to activate a catalog or promise an unverified entitlement.

## Resource limits

| Resource | Verified repository behavior |
| --- | --- |
| Active projects | Free project admission allows one active project per account/workspace. Additional project admission requires an eligible active Team subscription or an active Flex subscription with positive credits. The inspected admission function does not enforce numeric paid project caps. |
| Outbound JSON payload | Default 256 KiB (`WEBHOOK_MAX_PAYLOAD_BYTES`); encoded JSON is validated. |
| Fan-out | Default maximum 25 destinations per submission (`WEBHOOK_MAX_FANOUT`); distinct active destinations must belong to the same project. Incoming matching destinations are also bounded. |
| Delivery attempt limit | Configured by `WEBHOOK_MAX_ATTEMPTS`, default 6. Not a guarantee that every failure will be retried. |
| Delivery request timeout | Configured by `WEBHOOK_REQUEST_TIMEOUT_SECONDS`, default 10 seconds. |
| Captured response body | Configured by `WEBHOOK_MAX_RESPONSE_BODY_BYTES`, default 4,096 bytes. |

Sources: [settings](../config/settings.py), [project admission](../apps/projects/creation.py), [payload validation](../apps/webhooks/payloads.py), [outbound fan-out](../apps/webhooks/fanout.py), [incoming gateway](../apps/ingress/views.py), [fan-out API guide](OUTBOUND_FANOUT.md).

The proposed Free/Flex/Team numeric caps on API keys, destinations, incoming sources, routing rules, reference bindings, registration keys and paid project counts are **not verified as enforced by this audit**. The pricing comparison explicitly labels them as proposed. Do not change that label until admission paths, concurrency safeguards, existing-resource behavior and deployed configuration have been verified for every listed resource. Do not infer that an unverified cap means unlimited use.

## Billing FAQ and release safeguards

- **Which price is authoritative?** The authenticated checkout's verified final amount, currency and terms. A planned list price or display-currency estimate is not a payment quote. Standard direct settlement is in GHS; do not call proposed USD offers active until the production catalog and checkout are verified.
- **Do automatic delivery retries cost additional event units?** No. A valid idempotent duplicate does not create another accepted event. Outbound fan-out consumes one unit for each delivery destination; an insufficient allowance must reject the entire request. See the outbound fan-out guide and published billing policy.
- **Where is my allowance?** Use the actual Billing/Usage response for the selected project. The inspected legacy `consume_event_quota` and `usage_snapshot` use project/month records and the purchasing project's subscription; public descriptions of workspace-wide pooled usage and paid-period resets must be verified against the serving metering implementation before promotion. The Free default comes from `CONTROL_DEFAULT_EVENT_QUOTA`; do not derive it from proposed marketing figures or assume it overrides an existing grant.
- **What happens when intake is rejected?** Legacy monthly quota exhaustion returns HTTP 429 with `EVENT_QUOTA_EXCEEDED`; legacy Flex credit exhaustion returns HTTP 402 with a `detail` message (not a machine-readable `code` field). Do not retry indefinitely or assume payment was automatically taken. Inspect the authoritative allowance and upgrade or replenish if appropriate.
- **Does returning from Paystack activate the purchase?** No. Verification must confirm settlement; if payment is pending or a debit is disputed, use the payment reference in Billing or contact support. Do not send card details or secrets.
- **Is automatic renewal enabled by a payment?** Existing eligible Team renewal depends on explicit consent and reusable authorization. Do not infer consent from a redirect or from a new USD checkout. Preserve existing completed purchase terms.

Sources: [legacy admission](../apps/webhooks/usage.py), [allowance readback](../apps/webhooks/allowances.py), [billing policy](../frontend/src/app/billing-policy/page.tsx), [project creation](../apps/projects/creation.py).

## Before publishing revised limits or offers

1. Verify exact serving revision, deployment settings, catalog response and authenticated allowance/checkout responses.
2. Reconcile project-scoped legacy accounting with any workspace or owner-scoped pooled allowance implementation and test expiry, reset, concurrent admission and existing purchases.
3. Verify each proposed resource cap at its actual write path, including concurrent creates, deletion and reactivation.
4. Verify checkout settlement, amount/currency matching, idempotent entitlement allocation and rollback compatibility. Do not make real charges solely to validate documentation.
5. Require exact-head CI, review and reliability/rollout clearance. This documentation is not a production approval or a billing activation.
