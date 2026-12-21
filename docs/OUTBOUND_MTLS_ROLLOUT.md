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

Use a dedicated API hostname for opt-in enterprise clients; never require a client certificate on the shared provider ingress hostname. Verify certificate acceptance at the edge and map the verified identity to an explicitly provisioned project/environment binding. Enforce API key scope and existing event admission/signature checks as before. Authenticate any forwarded certificate facts through a private authenticated edge-to-origin channel; never accept a public caller's certificate identity header. Rehearse revocation, rotation, cross-tenant denial, provider compatibility, proxy bypass and certificate lifecycle before publication.

## Release gates

All stages must pass focused and full backend/Go tests, exact-head review and CI, and disposable development delivery tests with a receiver that requires a client certificate. Inspect operational metrics and failure classification without exposing secrets. Merge only independently safe changes into backend-dev. No production or default activation is authorized by this foundation.

### Credential preparation checkpoint

Preparation is available to an MFA-verified workspace owner/admin with a fresh local-authenticator session (20 minutes) only after an
operator issues the scoped, time-limited custom-contract entitlement through
`stage_project_mtls`. The existing billing system has not yet implemented
custom Enterprise contracts: neither an unknown plan nor Team automatically
grants access. This entitlement does not activate mTLS and must only represent
an existing approved commercial contract.

The preparation API is `GET/PUT/DELETE /control/v2/projects/{project_id}/destinations/{destination_id}/mtls/`.
PUT receives `certificate_pem` and `private_key_pem` over HTTPS; no arbitrary
scope, activation, or server-CA fields are accepted. GET/PUT/DELETE expose only
state, entitlement status, fingerprint and dates. The UI should label
`prepared` explicitly; activation is unavailable and delivery authentication
does not change. DELETE revokes and erases stored ciphertext (without deleting
the destination). A credential binds to account, project, persisted
environment, destination, exact receiver URL digest and generation using the
existing deployment-managed ingress encryption key. A URL change invalidates
the preparation. Deployment-key rotation must preserve or intentionally
re-provision this encrypted material; never copy the ciphertext into logs or
plaintext config. The production ingress key is required, no development
fallback.
