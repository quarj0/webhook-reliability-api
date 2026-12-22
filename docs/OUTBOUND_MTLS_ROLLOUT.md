# Enterprise webhook mutual TLS: staged delivery rollout

## Feature scope

This is an implementation in progress, **not an enabled entitlement or customer API**. The first slice provides a bounded, destination-specific Go transport and tests it over a filtering HTTP CONNECT tunnel. Existing HTTP delivery, HMAC signing, provider authentication, quota logic and network isolation are unchanged. No customer configuration can select this path yet. TLS alone authenticates transport; it does not replace Hookstride's signed webhook envelope or receiver authorization.

### Stage 1: transport foundation (this change)

- Accept a leaf-first bounded PEM certificate chain and its matching unencrypted private key. Require leaf client-auth EKU, non-CA leaf, valid time window, suitable signing key and a matching key pair. Redact all validation errors.
- Use one fresh, single-attempt transport per exact project/destination/URL. Permit only a matching signed POST. Do not share connection pools between destinations—even those on the same hostname—or fall back to an unauthenticated request on handshake failure.
- Retain the existing explicit filtering HTTP CONNECT proxy, its error classification, server certificate/hostname validation using system trust roots, HTTPS receiver requirement, deadlines and no-redirect rule.
- Restrict this foundation to HTTP proxies. Go uses transport TLS configuration for an HTTPS proxy handshake as well as the receiver handshake; permitting that without separate TLS state risks presenting a customer's client certificate to the proxy. Rehearse the actual filtering-proxy topology before enabling this feature.
- A customer's receiver must configure its own trusted client CA and require certificate authentication. A receiver that does not request a client certificate gets no HTTP body; the scoped proxy tunnel checks the completed TLS handshake first. A server that requests but does not verify certificates cannot be proven to enforce trust by the sender. Do not advertise negotiated mutual authentication based on HTTP status alone.

### Stage 2: control plane and configuration projection

Before any runtime activation:

1. Verify enterprise/custom plan entitlement, operation-specific role and the canonical account/project/destination/persisted-environment scope in a single transaction, including during revocation and rotation. Store private key and chain encrypted at rest using deployment-managed keys; limit payload sizes and reject invalid pairs before saving. Never return raw key or certificate on GET/list; expose only fingerprint, expiry, configured status and rotation time. Record a redacted audit event.
2. Bind encrypted worker configuration to the project and destination through versioned AEAD associated data. Use a new v4 config version reserved separately from Standard Webhooks v3; old workers must fail closed, not silently dispatch without mTLS. Revalidate current generation and entitlement before each attempt. Disabled/expired/revoked credentials must never fall back to signed-only delivery.
3. Publish atomic config generations through the existing authenticated config sync path. Project-level environment and destination ownership must match the claim. Test rotations, stale leases, replay, cross-project and cross-environment access, malformed data and old-worker behavior. No credential or unredacted TLS error may appear in logs, traces, events, metrics or response records.
4. Wire the validated transport to the worker dispatch path only after generation/entitlement validation. Confirm signed/custom auth headers and payload snapshot behavior remain intact. Preserve network-enforced SSRF policy and sender timeouts. Audit private destinations, metadata endpoints, redirects, DNS rebinding and proxy failure; a failed mTLS connection is not a reason to bypass the proxy.
5. Add destination-specific controls to the original dashboard without enabling unavailable features. Add expiry warnings and explicit certificate rotation/revocation. Use customer-provided certificates first; do not create a hosted CA or introduce a per-customer vendor subscription without an explicit product decision.

### Stage 3: inbound mutual TLS (separate rollout)

Use a dedicated API hostname for opt-in enterprise clients; never require a client certificate on the shared provider ingress hostname. Use raw TCP passthrough to the dedicated Go TLS listener and map the actual TLS-verified client identity to an explicitly provisioned project/environment binding. Enforce the distinct mTLS token scope and existing admission checks before any event write. Do not accept forwarded client certificate headers or fallback to the public API key listener. Rehearse revocation, rotation, cross-tenant denial, provider compatibility, proxy bypass and certificate lifecycle before publication.

## Release gates

All stages must pass focused and full backend/Go tests, exact-head review and CI, and disposable development delivery tests with a receiver that requires a client certificate. Inspect operational metrics and failure classification without exposing secrets. Merge only independently safe changes into backend-dev. No production or default activation is authorized by this foundation.

### Credential preparation checkpoint

Preparation is available to an MFA-verified workspace owner/admin with a fresh local-authenticator session (20 minutes) only with a current approved canonical Enterprise agreement. No project- or
workspace-specific feature rollout grant is needed. The agreement includes mTLS
for every eligible project; Free, Flex, Team, expired or unapproved agreements
do not grant it. The retired `stage_project_mtls` cannot issue commercial
entitlements. Existing staged rows and legacy credentials are not backfilled as
commercial agreements. Credential preparation is not runtime activation.

The preparation API is `GET/PUT/DELETE /control/v2/projects/{project_id}/destinations/{destination_id}/mtls/`.
PUT receives `certificate_pem` and `private_key_pem` over HTTPS; no arbitrary
scope, activation, or server-CA fields are accepted. GET/PUT/DELETE expose only
state, entitlement status, fingerprint and dates. The UI should label
`prepared` explicitly; activation is unavailable and delivery authentication
does not change. DELETE revokes and erases stored ciphertext (without deleting
the destination). A credential binds to account, project, persisted
environment, destination, exact receiver URL digest, agreement identity and generation using the
existing deployment-managed ingress encryption key. A URL change invalidates
the preparation. Deployment-key rotation must preserve or intentionally
re-provision this encrypted material; never copy the ciphertext into logs or
plaintext config. The production ingress key is required, no development
fallback.

### Runtime authority rehearsal

The next dormant Go slice stores an immutable required-mTLS marker with
scope, generation, per-publication nonce and short expiry. An old ordinary
publisher cannot replace a required config, extend its lifetime, or delete
the fence on an active destination. Permanent account erasure of an inactive
project after event cleanup remains possible for the privileged deletion
role. Owner-only projector/lease check functions are not granted to runtime
roles by this slice.

The actual Go worker resolves required v4 only; it never falls back to the
shared HTTP client. It verifies the precise project/workspace/destination,
configuration digest, generation, lease and expiration before dialing and
again after the filtered CONNECT TLS handshake but before any application
body. The regression uses actual PostgreSQL admission/lease, a filtering
proxy, and TLS authentication plus either legacy Hookstride HMAC or Standard
Webhooks signatures. The v4 wrapper preserves the existing v1/v2/v3 delivery
contract without reinterpreting the signing protocol; polling destinations
remain outside the HTTP credential and projection audience. A
revocation after TLS completes prevents the subsequent HTTP request. The
projector is wired to the explicitly commissioned staging fleet snapshot
only. It is not activated on any deployed destination. Before self-service activation, require a paused or
fresh receiver and authoritative marker acknowledgment so ordinary deliveries
cannot be observed as mutually authenticated during mixed-version rollout.

### Staging runtime commissioning (operator-only; default off)

On globally commissioned staging, the existing owner fleet transaction derives
short-lived `mtls_runtime_authority` rows automatically for all current eligible
Enterprise projects from canonical billing and the verified Go allocation. Each
row still binds the exact project/workspace, staging publisher and worker roles,
mode and expiry. No operator workspace allowlist or manual commercial grant.
Globally grant the scoped publisher EXECUTE only for the four publish and
tombstone functions; the owner checks role readiness, locks the verified workspace
then SET LOCAL ROLE. An unrelated project/workspace pair remains forbidden. The ordinary publisher cannot forge
a new nonce to bypass the configuration guard. The worker's only additional
permission is EXECUTE on `verify_mtls_delivery_claim` for its assigned role.

The separately approved staging database must be named
`hookstride_go_staging`, match the pinned target, and use explicitly set
`HOOKSTRIDE_GO_STAGING_MTLS=1` and
`HOOKSTRIDE_GO_STAGING_MTLS_PUBLISHER_LOGIN`. No deployment role grants are made automatically. Before resuming a receiver,
`prepare_mtls_staging_runtime` requires an existing commissioned Production
project in that dev database, exact confirmations, valid contract and
credential, and an already paused and drained Go destination. It commits
the sticky Go tombstone before releasing the locked Django update. If
configuration is disabled, expired, revoked, or changed, the receiver is
never silently downgraded to ordinary signing; an invalid receiver is
tombstoned independently while unrelated ordinary destinations continue.
Explicit decommissioning/opt-out is a separate operator procedure, not
credential deletion or rotation.

Current local acceptance includes actual Django/PostgreSQL projection to the
restricted Go publisher, v4 scope and signing, revocation tombstone, ordinary
receiver isolation, and actual TLS receiver delivery. This document is not
authorizing a production deployment, grants, or customer certificate creation.


### Read-only development projection verification

After preparing a paused, drained destination, deliberately resuming the disposable
receiver, and waiting for normal config sync, run the new command from the configured
development sync environment:

```sh
python manage.py verify_mtls_staging_projection \\
  --workspace "$WORKSPACE" --project "$PROJECT" --destination "$DESTINATION" \\
  --expected-target-id "$STAGING_TARGET_ID"
```

The command requires the already configured staging sync connection and the pinned
staging database identity. It reads only a boolean from Go, checks the exact active
workspace/project/destination, current credential generation, worker authority and
bounded expiry, and does not expose encrypted credentials. A successful result
means the current projection is present, not that a receiver accepted a TLS client
certificate. Complete the disposable signed delivery, receiver identity, retry and
revocation acceptance separately; do not infer success from a conventional HTTP health
check or from Django credential preparation alone.

### Customer-requested required transport (development)

After infrastructure has been independently commissioned and the normal
fleet owner observes current exact outbound authority, the existing
destination mTLS metadata advertises `activation_available`. No individual
workspace feature switch is needed. An eligible MFA-verified administrator
pauses the exact destination, uploads a valid matching identity, and sends
an empty POST to its existing control-plane mTLS resource. HTTP 202 means
the request is pending, **not** that a TLS handshake was verified.

The pending request is stored on the credential, and PostgreSQL rejects
resume or receiver URL changes even through older destination writers. The
normal trusted fleet cycle retries only the actual current generation after
its previous transaction commits. At most four pending requests are started
per workspace cycle, with a two-second launch budget and short database
statement/lock limits. Attempts are durably ordered least-recently attempted
first, so a receiver that stays draining cannot starve later eligible
requests. The Go marker is committed before Django
acknowledges `required_at`; a failed or ambiguous receipt cannot permit signed-
only operation. After acknowledgement, the customer can explicitly resume
and validate an actual receiver handshake; this does not weaken revocation,
expiry or rotation behavior.

Cancellation is deliberately unavailable once the request is persisted because
a lost Go acknowledgement is indistinguishable from a committed sticky fence.
If a certificate expires or is revoked while pending, keep the destination
paused and upload a replacement identity when eligible. If the plan expires,
renew the contract and prepare a current certificate, or retire the paused
destination and explicitly create a distinct receiver if permitted by plan.
Unused destinations can use the existing deletion workflow; preserve
destinations with delivery history in paused state. Never clear a potentially
committed Go tombstone or reuse its destination identity for plain delivery.
This adds no live DNS, trust roots, role grant, billing contract or deployment.

### Customer API projection readback

After the existing verified fleet publication commits, a bounded readback records
only the exact workspace/project/current commercial agreement, handoff epoch,
credential generation and the shortest verified expiry. The destination's
`delivery_authentication_enforced` and `projection_verified_until` report this
current, active, generation-matched Go projection, not proof that an individual
receiver accepted a TLS handshake. A paused, expired, replaced, revoked or
unverified projection cannot report enforcement. The source API also rejects
activation readiness from a prior contract or handoff, even while the old receipt
has not yet expired. No ciphertext, key, fingerprint, role or connection string
is exported by the readback; no extra customer enable switch is required.
