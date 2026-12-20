# Braintree sandbox verification

Hookstride lists Braintree in the source catalog; native callback intake
remains disabled. This change adds a local rehearsal with the
[Braintree Python SDK](https://developer.paypal.com/braintree/docs/guides/webhooks/parse/python/)
instead of reintroducing Hookstride's handwritten signature verifier. It
does not change the signature protocol used by Braintree.

## Verification rehearsal

1. Install the isolated dependency group with `uv sync --group braintree-sandbox`.
2. Use only disposable sandbox API credentials. Inject
   `BRAINTREE_SANDBOX_MERCHANT_ID`, `BRAINTREE_SANDBOX_PUBLIC_KEY`, and
   `BRAINTREE_SANDBOX_PRIVATE_KEY` through an approved secret store, not a
   terminal argument, source file or chat. Set
   `HOOKSTRIDE_BRAINTREE_SANDBOX_VERIFY=1` only in the isolated verification job.
3. Feed the exact original form body from an approved sandbox callback
   capture to `python manage.py verify_braintree_sandbox_callback` on stdin.
   The command logs only the verified event kind; do not log the form body.
4. Check that the real callback verifies, any mismatched credentials fail, and
   a retry produces the same source-scoped identity. SDK-generated fixture
   tests are not evidence that the sandbox actually sent a callback.

Before exposing a Hookstride callback, implement Braintree's endpoint
verification challenge and a private, tenant-scoped bridge between the Go
receiver and this SDK. Keep encrypted credentials scoped to the owning
source, bound the request/SDK worker and preserve Go's existing atomic
receipt, outbox and quota rules. Return 2xx only after durable acceptance.
Verify the sandbox request, receipt, retry, and test receiver together;
do not activate any live source or test credential outside dev.
