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

## Private verifier transport (not enabled)

The sandbox SDK verifier and Go client communicate only over a private Unix
socket. The Python service is not a Django route and has no listener by
default. Neither component publishes source metadata or enables a public
callback. The verifier handles signed notification parsing and the pinned SDK's
legacy `bt_challenge` method; the modern sandbox Control Panel Check URL sends
a signed `check` POST and must be exercised through the durable Go path.

For a disposable fixture run, use
`uv run --group braintree-sandbox pytest tests/test_braintree_private_verifier.py`.
These tests exercise wire-format HTTP, exact authentication and scope,
receipt consistency, and the SDK challenge with synthetic credentials. The
Go private-client tests use a synthetic transport; these do not prove a
deployed socket or callback.

For a later approved sandbox-only deployment, inject the existing three sandbox
credentials into the isolated process and a dedicated random 32-byte hex token
as `HOOKSTRIDE_BRAINTREE_PRIVATE_TOKEN` into Go and the verifier. Configure a
private shared socket directory owned by the verifier/Go group; it must not
be world accessible and must not be mounted into other services. Set
`HOOKSTRIDE_BRAINTREE_PRIVATE_SOCKET` to an absolute path inside it and
`HOOKSTRIDE_BRAINTREE_PRIVATE_MODE=sandbox-only` only in the approved dev worker.
Bind one verifier to the exact owning workspace, project, source and activation
using `HOOKSTRIDE_BRAINTREE_WORKSPACE_ID`, `HOOKSTRIDE_BRAINTREE_PROJECT_ID`,
`HOOKSTRIDE_BRAINTREE_SOURCE_ID` and `HOOKSTRIDE_BRAINTREE_ACTIVATION_ID`.
The credentials belong to this single scope in the secret store, not the Go
source snapshot, CLI arguments, Git, or logs. Rotate the token and credentials
together with scope changes, and replace the worker and socket on rotation.

Still required before exposing a Hookstride callback: load scope from the
verified Go context, check that the active authority and source belong to
the intended isolated dev project, then wire the private client to Go intake.
Route only verified events through the existing atomic receipt, outbox and
quota transaction, using a source-scoped retry identity. Check authorization
again inside that transaction; verifier success is not durable acceptance.
Return 2xx only after durable acceptance for a provider POST.
Verify the sandbox request, receipt, retry, and test receiver together;
do not activate any live source or test credential outside dev.
