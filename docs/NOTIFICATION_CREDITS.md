# Prepaid notification credits (candidate)

Separate from event credits and subscription renewal. Packs are shared by a workspace, bought through the owner-scoped existing Paystack checkout with plan_code notification_credits. Quantity, GHS minor-unit amount and currency are fixed in the local record at checkout; verification must match the record. No automatic purchases or renewal.

An owner must explicitly enable paid overflow per project. Included 1–5 per-project hourly limits and shared included limits are unchanged. Only a newly created durable failure/recovery outbox that would otherwise be suppressed can consume one paid credit. Test messages never spend paid credits. Paid project and workspace UTC hourly limits are independent. Retrying a reservation is not a second charge; admission reserves credit even if downstream delivery later fails or is suppressed. Verified refunds freeze remaining pack credits; partial or consumed refunds require review.

Default disabled. Set all four optional settings only after pricing approval, full PostgreSQL/concurrency, Paystack sandbox payment/refund, account erasure and combined frontend acceptance. No published price or live change. Audit other billing consumers and Go/Django coexistence before release.
