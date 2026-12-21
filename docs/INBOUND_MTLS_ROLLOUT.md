# Isolated inbound mutual TLS listener

This development slice adds the opt-in Go command `serve-mtls-ingress`. It
is not a new public route on the ordinary API or provider ingress listener;
deploying the old commands does not enable it. Existing ordinary keys are
unchanged, and the dedicated mTLS listener accepts only new, distinct
`whmtls_` credentials.

The listener requires a dedicated TLS endpoint named `mtls.<domain>` or
`mtls-dev.<domain>`. Terminate TLS in Go, or use TCP passthrough to this Go
listener. A normal HTTP reverse proxy or forwarded client certificate header
is not a substitute for the actual TLS connection. Do not redirect clients
from the ordinary hostname or require certificates on existing provider
endpoints.

Configuration (none is required for existing runtime commands):

- `HOOKSTRIDE_GO_MTLS_HOSTNAME`: fixed dedicated public DNS name.
- `HOOKSTRIDE_GO_MTLS_LISTEN_ADDR`: dedicated TCP listen address.
- `HOOKSTRIDE_GO_MTLS_SERVER_CERT_FILE` / `HOOKSTRIDE_GO_MTLS_SERVER_KEY_FILE`:
  server certificate chain and private key; key file must be private.
- `HOOKSTRIDE_GO_MTLS_CLIENT_CA_FILE`: operator-managed PEM trust roots.

A trusted projector must write short-lived rows in
`hookstride_data.inbound_mtls_keys`, with an exact certificate leaf SHA256,
external token SHA256, separately generated cryptographically random internal
digest (never a raw token and never derived from one), workspace/project/
environment, generation and expiry. The internal digest is a synthetic key
row used exclusively in the existing durable event-write transaction. The
customer's raw `whmtls_` token is a separate audience and is never an ordinary
API key. The old public parser accepts only `whrk_`; there is no compatibility
fallback. A synthetic digest copied as bearer material hashes to a different
value, and no external caller knows a valid preimage.

The TLS gate verifies both actual TLS client authentication and the distinct
mTLS token. It passes only an internal Go request context to existing intake.
The mutation must lock and recheck the exact fingerprint, external/internal
digest, canonical workspace/project/environment and generation, active key,
expiry and scope in the same transaction as event/destination authorization,
quota and durable enqueue. The listener only accepts single/fanout writes;
replay, read, provider, admin and legacy routes are not reachable. Grouped
single intake is not used for these credentials, so the binding is not lost
or substituted by a different request's context. Revocation or rotation
blocks new mutations, including on already-established TLS connections.
In-flight committed transactions are not rolled back after revocation.

**Not activated:** the trusted entitled customer registration and projection
service, private CA lifecycle, infrastructure wiring and hosted end-to-end
evidence are still required. Legacy configuration sync can revoke a synthetic
key it does not recognize; this stops mTLS intake but cannot downgrade it.
An old mTLS staged listener cannot start with the new deployment configuration
because it requires the prior file-binding environment variable; never
provision that variable. The Go runtime still supports only its existing
Production project environment. Test deployments do not share production
database or certificates.
