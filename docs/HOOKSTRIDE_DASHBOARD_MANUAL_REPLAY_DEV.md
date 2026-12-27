# Development dashboard manual and bulk Go replay

The authenticated dashboard uses its existing project controls. It must not
receive a customer API key, the private history credential, or a Go service
credential. Manual replay creates a new metered event. Bulk replay is Flex/Team
only, bounded to 25 explicitly selected failed originals, and reports accepted
and unsuccessful/unconfirmed items individually. It never claims delivery from
an acceptance receipt. Automatic replay remains a separate, no-extra-charge
recovery mechanism and is not granted by this credential.

## Service authentication in Development

By default, Django and config-sync derive a separate replay key from the shared
32-byte ingress encryption root using a replay-specific HMAC domain.
Only the isolated Coolify development resources (Django API and Go config-sync)
receive the optional `HOOKSTRIDE_GO_DASHBOARD_REPLAY_TOKEN`. For an override, provision a separate
`whrr_` followed by 64 lowercase hex digits, using the deployment secret manager
to put the same high-entropy value on those two resources. Do not store it in
source, command history, chat, client JavaScript, the public API or worker
containers. It is not the existing `whdr_` history token. No new infrastructure
or vendor is required.

Deploy the reviewed development images. The schema initializer adds an empty
private grant table. The existing commissioned fleet sync derives scoped
credentials for the precise workspace, project and ownership handoff; it
publishes only their digests, current generation, finite expiry and bulk plan
eligibility. The private Go route uses the already configured dashboard
origin and normal project admission and metering. The regular customer API,
history credentials and inbound mTLS credentials cannot use the private route.
No public alias is registered.

Global commissioning applies to every active commissioned Production workspace
using its canonical current entitlement. Free includes single manual replay;
Flex and Team additionally include bulk. Never select particular workspace or
project IDs as a commercial allowlist: each exact scoped credential is derived
automatically by the recurring fleet sync.

If the override is malformed, key material unavailable, schema not initialized, credentials
mismatch or the project is not currently commissioned with an unsealed,
unexpired finite grant, dashboard replay stays unavailable. Older
uncommissioned deployments continue using their existing behavior.

## Verify the real dev dashboard

1. Use a disposable Development Production project with an active HTTP
   destination and isolated receiver. Obtain a real terminal failure through the
   user's normal Go delivery flow. Do not mutate any existing production-rehearsal
   fixture. The dashboard's project bulk-replay capability must show
   `runtime=go` and `manual_available=true`; for Free, `available=false`.
2. Replay the failed original from Delivery Inspector, then inspect the new
   original-linked event and receiver attempt; acceptance must not be called
   delivery. Repeat with the same request UUID after a deliberately interrupted
   confirmation and verify the same new event ID and no extra meter charge.
3. With an authorized disposable Flex/Team test workspace, select terminal failed
   originals in DLQ; bulk result contains exactly the selected rows with each
   accepted event ID or precise failure. Verify only the actual admitted new
   events consumed allowance, including retry of the exact partial request.
4. Deny foreign workspace/project, Viewer role, revoked session/grant, stale
   handoff, and non-terminal events; verify no new event or meter change.
5. Verify that a handoff change invalidates previously issued credentials.
   Removing an override restores automatic derivation on the next deployment.

Local and hosted PostgreSQL tests use a disposable database and show grant
scope, per-item receipts, key revocation between authorization and mutation,
and exactly-once metering. They do not replace live isolated acceptance.
