# Temporary Beta webhook receiver

Use this only for the zero-downtime rehearsal on the Hookstride staging VPS. The
receiver has a dedicated container, no database access credentials, no host port
and no access to Docker. The installer creates one exact-path router at
`api-dev.hookstride.com` and does not touch existing routers or deploy an app.
It reuses the local, verified blue slot image by immutable image ID. It expires
after two hours. All fixture receipts are removed on explicit cleanup; export
the receipt summary to private staging evidence first.

Keep both ordinary staging deployment paths paused. From a root-controlled
directory containing the reviewed scripts, on the VPS host:

```sh
sudo python3 -m scripts.staging_webhook_fixture setup --deployments-fenced
```

If the private Docker health check timed out before producing a destination URL,
use `setup --retry-incomplete --deployments-fenced` with the updated scripts.
It retries transient Docker timeouts for up to 60 seconds and only archives
an incomplete state directory when no fixture container, fixture route,
binding, or receipts exist. No route or API slot is cleaned up by this flag.

In the **dev** dashboard, open workspace **Beta**, project
`49f09150-50ac-456d-a8b2-d5a0878f0677`. Create a dedicated destination named
`Beta cutover fixture (temporary)` using the URL printed by setup. Leave the
standard Hookstride envelope enabled and do not attach live sources or
customer traffic. In a private terminal on the VPS:

```sh
sudo python3 -m scripts.staging_webhook_fixture bind --deployments-fenced
```

Enter this staging destination's ID and its signing secret at the prompts.
Do not send the secret in chat, save it in shell history, or pass it as a
command argument. A receipt is only acknowledged after the valid signed raw
envelope and its scoped run, destination and event identity are checked and a
minimal receipt has been flushed to disk. The fixture accepts only the event
type `fixture.cutover`, with data containing the printed `run` and an integer
`sequence` from 0 to 511. It rejects signatures more than five minutes old,
foreign destinations, invalid envelopes and expired runs.

Before any public switch, first send exactly one dedicated synthetic event from
Beta to the fixture, with a unique idempotency key. Compare the API's accepted
event ID and sequence with the receipt. Then use a bounded synthetic stream and
an independent authenticated health probe during the public staging cutover.
Record the idempotency keys, accepted event IDs, and receiver receipts. Treat
unconfirmed accepts, missing or conflicting IDs, or any continuity failures as
a failed rehearsal; never silently replay uncertain requests. This fixture alone
does not operate the cutover, prove the deployment, or enable dev features.

```sh
sudo python3 -m scripts.staging_webhook_fixture receipts --deployments-fenced
```

Once the original public route is verified and delivery is drained, disable
and remove only the temporary Beta destination, then remove the fixture.
Retain the original Coolify API and both staging slots until the separate
release procedure authorizes cleanup.

```sh
sudo python3 -m scripts.staging_webhook_fixture remove --deployments-fenced
```
