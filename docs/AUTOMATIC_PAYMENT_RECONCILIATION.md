# Automatic payment verification

A reserved reference is unverified until a matching Paystack verification
response reports a state. Only provider-confirmed pending/ongoing/processing
or queued transactions display Pending. Terminal status is never guessed from
a timeout. Verified success is applied through the existing locked, idempotent
settlement. Verified success with an entitlement conflict is shown under review.

Celery Beat schedules a bounded, read-only verification sweep every minute;
each reference is claimed for five minutes and the batch is capped at ten.
The renewal scheduler continues to own automatic renewal references. No sweep
initiates a charge. Signed webhooks and automatic browser callback verification
remain supported. The dashboard refreshes visible unresolved history and does
not offer manual verification buttons. Historical local failed records without
provider evidence are also rechecked. No live payment is used in validation.

For a manual initialization that never returned a checkout URL, record a keyed
integration identity (not the raw API key). After one hour, only an explicit
missing-reference response from verification under that same integration can
release the automatic-renewal fence. The reference remains internally unverified,
customer-visible as unverified, eligible for reconciliation and subject to the
account-erasure fence. Network errors, historical records without evidence,
issued checkouts, key changes, and automatic renewal references remain fenced.
A matching provider transaction clears the absence marker. Verify this policy
against Paystack sandbox before release; the grace interval is a conservative
candidate policy, not a provider guarantee.
