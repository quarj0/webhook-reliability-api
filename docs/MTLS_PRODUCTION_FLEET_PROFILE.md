# Verified production mTLS infrastructure

The Go/Django fleet uses the reviewed production database name `hookstride`
and the existing `HOOKSTRIDE_GO_FLEET_TARGET_ID` assigned by the owner. A
matching name alone never authorizes publication. The owner connection
must verify the deployed database UUID, current fleet worker and schema.
Do not rename or recreate a database to satisfy this check.

Set these infrastructure identities on the production Go config sync service:
`HOOKSTRIDE_GO_MTLS_PUBLISHER_LOGIN`, `HOOKSTRIDE_GO_MTLS_LISTENER_LOGIN`, and
`HOOKSTRIDE_GO_MTLS_INGRESS_WRITER_LOGIN`. The existing
`HOOKSTRIDE_GO_FLEET_WORKER_LOGIN` must match actual project ownership.
Do not reuse roles between these four audiences. Use the same verified
production pin for config sync and the dedicated listener. Secure DSNs and
certificates stay in the deployment secret manager.

The publisher is restricted to the existing exact projections/tombstones and
the owner may set that exact role; the worker retains its scoped delivery proof.
The listener and ingress writer both need the existing authenticated lookup and
new read-only `mtls_service_target_ready(uuid)` EXECUTE grant. The listener also
needs the scoped `record_mtls_listener_presence(text,text,timestamptz)` grant and
must not have direct relation access to the protected project, event or key
records. None of these grants is applied by the application.

The production listener uses separate read/write TLS-verified connections on
the same verified target, provisioned DNS/SNI, server certificate and client
trust for `mtls.hookstride.com`. A heartbeat confirms only the actual listener
socket and certificate deadline; it is not proof of external TLS reachability
or a successful receipt. Test signed ingress with a scoped disposable client
certificate and signed outbound delivery using the reviewed egress proxy before
production operation. No DNS, TLS or grants were changed by this code.

Without these exact prerequisites inbound mTLS stays unavailable. Outbound
requires its own publisher and worker proof with a valid canonical Enterprise
contract; missing inbound infrastructure does not stop unrelated ordinary
deliveries. A required mTLS receiver is never sent ordinary signed HTTP.
Manual staging CLI and staging-specific environment parameters remain
staging-only; production uses canonical fleet readiness and scoped plan
eligibility, not an enable flag or workspace allowlist.
