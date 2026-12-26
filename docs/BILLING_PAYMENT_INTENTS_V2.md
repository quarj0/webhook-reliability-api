# Control v2: one-time payment intents

This is an additive backend contract, not a pricing or entitlement cutover. It reuses
the current canonical prepaid Team and Flex catalog, charge ledger and Paystack
verification. It does not turn on renewal, automatic top-up, public checkout,
consumption-based billing, or Enterprise contracts. Testing project IDs cannot buy
credits or access receipts. Existing callers do not have to change.

## Contract

- `POST /control/v2/projects/{project_id}/billing/payment-intents/` creates an
  intent. Supply a Control token for the active project workspace's verified owner,
  `Content-Type: application/json`, and a stable `Idempotency-Key` for this logical
  purchase (1–128 ASCII letters, digits, or `_.:-`). A project API key is not allowed.
- Team: send `plan_code: "team"`, the exact displayed integer
  `expected_amount_minor`, uppercase `currency`, and `expected_team_events` for
  the current pass. Flex: use `plan_code: "flex"`, the exact displayed integer
  total `expected_amount_minor`, `currency`, `expected_flex_credits` for the
  complete order, and optionally `flex_bundles` (default 1). Caller values only
  confirm the displayed terms; the server's current catalog decides the charge
  and grant. Unknown fields, including automatic renewal, are rejected.
- Retry an interrupted request with the **same** key and values. The original owner,
  project/subscription and normalized request must match. Reusing the key with
  different terms gives 409. Another logical event-plan purchase waits while the
  workspace has an unresolved payment. Existing checkout routes respect an
  unresolved new intent too; they retain their prior behavior when none exists.
- An initial 201 may carry `requires_payment` and the provider link. This is not
  payment and grants nothing. An initial 202 may carry `unconfirmed` with no link
  when Paystack's initiation outcome is uncertain. A repeated POST or
  `GET /control/v2/projects/{project_id}/billing/payment-intents/{id}/` returns
  the existing receipt (200) without reinitializing Paystack. A concurrent retry
  may temporarily see `initializing`; the persisted receipt is safe to poll.
- Receipts contain the intent ID, immutable payment reference, status, plan,
  amount, currency, creation time, and a nullable authorization URL. Links are
  returned only for verified current checkout integration and still-authorized
  owners; pending/terminal payments, changed credentials and unknown results
  never disclose a link. All responses are private/no-store.
- Only the existing server-to-server reference/amount/currency verification and
  settlement changes billing state. An explicit delayed no-initialization result
  from the original integration can mark an unissued intent expired; unclear
  outcomes are not recreated. A pay-link already issued must be reconciled as
  pending/succeeded/failed/abandoned rather than expired by a local clock.
  `review_required` means a provider result still needs reconciliation and is
  not confirmation that any entitlement was granted.

## Release boundary

This draft uses synthetic payment responses. Before wiring any purchaser UI,
verify initialize, duplicate retry and matching signed callback with Paystack's
test integration and a disposable project, never a real customer payment. Confirm
that the provider test checkout returns an HTTPS `*.paystack.com` authorization
link, the edge preserves `Idempotency-Key`, and the standard reconciler operates
with the same integration as initialization. Do not ship or configure commercial
price changes, a new metered mandate, or charge/refund operations from this draft.

### Provider integration continuity

New intent references settle or reverse credits only under the integration identity persisted at reservation. An unavailable or changed integration and a missing intent anchor fail closed; they do not mark the payment failed or issue a replacement charge. Reconcile outstanding payments against the original verified integration before changing payment credentials; otherwise hold them for explicit operator reconciliation. Historical non-intent references retain their existing verification behavior.

## Session authority and provider reconciliation

Reservation and idempotent retry require the exact active persisted Control session under the actor/workspace/owner locks. Receipt construction (including after provider I/O) independently checks the current session and exact SAML workspace; an expired or revoked session receives no payment link or receipt. Reconciliation of the already-authorized provider result remains independent of the session; a fresh owner session can resume the original existing intent, never initialize a duplicate. External provider I/O never holds these authorization locks.
