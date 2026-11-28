# Team prepaid periods and optional renewal

- Team: 100,000 accepted event units per verified 30-day purchase. No calendar-month reset. An early verified renewal extends access and queues the next 30-day allowance; it does not refill the current window.
- Free remains calendar-month based; Flex retains its unspent credits. Team units are spent before eligible Flex credits. Undated manual grants retain their existing monthly behavior. Existing dated passes without a period counter conservatively inherit overlapping monthly usage until the next paid window.
- Payments remain project-specific; consumption is workspace-wide. The Go pilot remains Free-only.

## Control API
Owner checkout: POST /control/v1/projects/{project_id}/billing/checkout/ with
`{"plan_code":"team","auto_renew":true}`. Omit auto_renew for ordinary manual
checkout. Show the exact amount, currency, 30-day cadence and cancellation
terms before consent. Opt-in requires a verified reusable card authorization
and the same checkout email; mobile money does not enroll. The billing GET
returns auto_renew_available, auto_renew and renewal_pending; it never returns
the authorization. DELETE /control/v1/projects/{project_id}/billing/renewal/
cancels future attempts, not a charge already in flight. Renewal is not enabled
merely by signing up, paying, or supplying a card.

## Deployment and verification
Set a separate Fernet key in PAYSTACK_RENEWAL_ENCRYPTION_KEY (empty disables
automatic charges). Never reuse production credentials in development. Test
Paystack test-mode enrollment, cancellation, expiry, provider errors, duplicate
webhooks and concurrent checkout/renewal. The task reserves one durable
reference and never repeats an uncertain charge; pending outcomes are verified
only. Unresolved payment attempts require reconciliation before new checkout.
A changed price, owner, or processed Team refund disables renewal. Do not
enable real charges or promote this draft until reviewed and tested.

The frontend must expose explicit opt-in, disable renewal, pending and failure
states, accurate per-period usage, and updated pricing/legal copy before rollout.
