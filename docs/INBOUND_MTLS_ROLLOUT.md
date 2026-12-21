# Isolated inbound mutual TLS listener

This development slice adds the opt-in Go command `serve-mtls-ingress`. It
is not a new public route on the ordinary API or provider ingress listener;
deploying the old commands does not enable it. The ordinary API-key flow
remains unchanged. Therefore this slice **does not enforce mTLS for an API key
on the ordinary API hostname**, and must not be marketed as full customer
mTLS enforcement.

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
- `HOOKSTRIDE_GO_MTLS_BINDINGS_FILE`: private file, atomically replaced by
  trusted configuration management. JSON version 1 contains `bindings`
  (an array, possibly empty), each with `certificate_fingerprint` (lowercase
  hex SHA-256 of DER leaf), `key_digest` (lowercase hex SHA-256 of the API
  credential, never the raw credential), `project` (canonical project UUID),
  `environment` (currently `production`, the only Go schema environment),
  and `expires_at` (RFC3339 timestamp, at most five minutes in the future).

The listener requires verified TLS client authentication AND an ordinary
project API key with event write scope. Both are bound to the same exact
project using the private projection and the current database authorization.
The existing intake's admission and durable destination authorization remain
in force. Only POST v2 single and fanout event writes are reachable; source
provider, read, replay, admin and legacy routes are not. Each request
re-reads the bounded private projection, including requests received on an
already-established TLS connection. An expired or missing binding cannot
authorize a new request. Requests already admitted may finish normally.

The operator-managed projection is an integration boundary, not a supported
customer API or a billing grant. Future activation requires an entitled
customer certificate registration and projection service, enforced
mTLS-required key policy that is also safe against old/plain runtimes and
API-key authorization downgrade, deployment topology with a dedicated
DNS/TCP TLS endpoint, and hosted end-to-end evidence. The existing test
environment remains isolated and this listener does not relax the production-
only Go environment constraint.
