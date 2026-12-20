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

## Optional isolated dev provisioning

Do not apply this overlay to the normal dev stack or to production. It expects
an isolated, already commissioned Go target and one explicitly approved dev
workspace/project/source/activation/destination binding. The
`docker-compose.go-staging.braintree-sandbox.yml` overlay is never selected by
a normal deployment. It removes the Go receiver's inherited edge labels,
host port, and dashboard network alias. The verifier container has no network.
Use Docker Compose v2.24.4+ and a separate Compose project, for example:

```shell
docker compose -p hookstride-braintree-sandbox \
  -f docker-compose.go-staging.yml \
  -f docker-compose.go-staging.braintree-sandbox.yml config --quiet
```

Set the corresponding target, workspace, project, private source, activation
and test receiver UUIDs in the approved private deployment configuration.
Use a newly generated source UUID that is not a dashboard source or reused
for another environment. The publisher reads the approved binding only on
refresh of a project with an existing Go fleet grant, after matching the
owning workspace, active same-project destination, exact Go target identity,
and committed activation. It creates no Django source row and publishes no
credentials. Its normal snapshot pruning removes the private entry when the
binding is unset or authority becomes invalid. Changing a binding requires
explicit approval and replacement of both worker and relay configuration.

Provide two distinct random 32-byte hex tokens from the secret store. The
SDK verifier token is shared only between Go and the SDK worker; the
capture relay token is shared only between Go and the approved capture relay.
The credentials for the disposable Braintree sandbox account go only to the
three SDK worker secret files. The overlay uses file paths, never credential
values, in the Compose environment. Mount the secret files from a private
directory readable only by the mapped non-root service identity, UID/GID
65532 in the container. Never place the files in the checkout, repository,
public environment logs, or chat.

Precreate separate verifier and capture-relay socket directories, owned by
the relevant mapped non-root users or private group with mode `0770`.
Do not add a world-accessible parent or attach the verifier mount to the
capture relay. Go mounts the verifier directory read-only; only the SDK
worker writes its socket. Configure the approved capture tool to connect to
the Go relay socket and POST the original provider form to
`/braintree/sandbox/` with the relay bearer. There is no TCP/HTTP route for
the private relay, and no public unregister/verify/challenge endpoint.
Do not reuse lingering sockets after an unclean shutdown; remove stale socket
files only after confirming their owning services have stopped.

A signed Control Panel Check URL notification (`kind=check`) follows the
same receipt path as another provider notification; the legacy SDK challenge
operation is private and not exposed to a vendor callback. The original
capture, the durable receipt, replay without a second quota debit, and
delivery to just the approved isolated receiver must be observed before
public rollout can be discussed. A generated SDK fixture or a completed
Compose render is not a Braintree-originated callback or deployment.
