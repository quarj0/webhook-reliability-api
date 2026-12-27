# Isolated inbound mutual TLS listener

Inbound client authentication is available under the Flex, Team and Custom
paid-plan contract once the shared dedicated TLS service is commissioned. The
Go command `serve-mtls-ingress` is a separate infrastructure listener, not a
customer feature toggle or a new route on the ordinary API. Existing ordinary
keys are unchanged; this listener accepts only distinct `whmtls_` credentials.

The listener requires a dedicated TLS endpoint named `mtls.<domain>` or
`mtls-dev.<domain>`. Development rehearses only `https://mtls-dev.hookstride.com:8443`
using a separate TCP entrypoint; a clean production 443 endpoint requires a
separate reviewed origin-protection topology. Terminate TLS in Go, or use TCP passthrough to this Go
listener. A normal HTTP reverse proxy or forwarded client certificate header
is not a substitute for the actual TLS connection. Do not redirect clients
from the ordinary hostname or require certificates on existing provider
endpoints.

Configuration (none is required for existing runtime commands):

- `HOOKSTRIDE_GO_MTLS_HOSTNAME`: fixed dedicated public DNS name.
- `HOOKSTRIDE_GO_MTLS_LISTEN_ADDR`: dedicated internal TCP listen address.
- `HOOKSTRIDE_GO_MTLS_PUBLIC_PORT`: actual dedicated external port (8443 for
  development, 443 for production only after separately reviewed protection).
  No user-facing feature switch.
- `HOOKSTRIDE_GO_MTLS_SERVER_CERT_FILE` / `HOOKSTRIDE_GO_MTLS_SERVER_KEY_FILE`:
  server certificate chain and private key; key file must be private. The leaf
  must be valid for the exact dedicated hostname and have server-auth EKU.
- `HOOKSTRIDE_GO_MTLS_CLIENT_CA_FILE`: bounded operator-managed PEM CA trust
  roots. Each root must be a current valid CA allowed to sign certificates;
  a client leaf, key, malformed block or expired CA cannot become a root.
- `HOOKSTRIDE_GO_MTLS_AUTH_DATABASE_URL`: distinct direct database login for
  exact certificate/token proof only. Its only additional schema access is
  EXECUTE on `lookup_inbound_mtls_binding`; it must not have direct read
  access to key/project tables. The separate admission writer uses
  `HOOKSTRIDE_DATA_PLANE_DATABASE_URL` and independently checks the same
  binding in the event transaction. Both logins must identify the same
  database/host/port but must be different actual logins.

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

**Not activated:** the entitled customer registration and restricted projector
are implemented below, but actual operator grants, CA trust lifecycle,
infrastructure wiring and hosted end-to-end evidence are still required. Legacy configuration sync can revoke a synthetic
key it does not recognize; this stops mTLS intake but cannot downgrade it.
An old mTLS staged listener cannot start with the new deployment configuration
because it requires the prior file-binding environment variable; never
provision that variable. The Go runtime still supports only its existing
Production project environment. Test deployments do not share production
database or certificates.

## Prepared customer credential and restricted publisher

The project-scoped control API prepares a public client-authentication leaf
certificate and a distinct one-time `whmtls_` token. A fresh local MFA
workspace administrator session, exact Production project/workspace and
current canonical paid workspace authority (Flex, Team, or approved Custom
agreement) are required. Every eligible Production project of that workspace
can use it without a workspace deployment allowlist. Archiving the paying
project does not remove purchased workspace benefits, but an archived target
project cannot prepare or publish credentials. The exact subscription
and uninterrupted security epoch (or approved Custom agreement) bind each
issued token; a lapse, cancellation, refund-driven plan downgrade, or
replacement authority cannot revive an old token. The token expiry is bounded
by the certificate and the paid period when finite. Renewal before expiry
preserves the epoch but does not extend an already issued token. Token readback
is masked metadata only.
Revocation does not delete the existing project; no public listener activation
or customer private key upload is part of this preparation slice.

The staging-only trusted projector reacquires a short-lived (at most two
minutes) exact workspace/project/environment/certificate/generation binding.
Owner-installed PostgreSQL functions `publish_inbound_mtls_binding` and
`revoke_missing_inbound_mtls_bindings` must be granted only to the trusted
configuration publisher in a separately reviewed deployment. They cannot
adopt an ordinary key digest, mutate another workspace, exceed configuration
expiry, or reactivate a revoked binding. The customer token's SHA-256 digest
is distinct from its synthetic internal transaction digest.

The explicitly staged fleet publisher acquires its existing serial
configuration lock before the authoritative Django snapshot, then runs these
functions in the same Go transaction after the ordinary key sweep. The
synthetic key is scoped to events:write and capped at two minutes. A subsequent deployment must configure the separate
dedicated TLS hostname, actual server certificate and customer-client CA
trust, exact restricted reader/writer privileges and dev-only acceptance.
No existing provider hostname, certificate or ordinary API key changes.

The owner fleet transaction automatically derives the exact scoped Go authority
for every current eligible paid-plan project when the global dev runtime and
role prerequisites are configured. No individual workspace commissioning list.
Set the globally approved role names `HOOKSTRIDE_GO_STAGING_MTLS_LISTENER_LOGIN`
and `HOOKSTRIDE_GO_STAGING_MTLS_INGRESS_WRITER_LOGIN` alongside the restricted
publisher and existing staging worker login; the underlying EXECUTE grants must
already exist. Missing grants fail closed without enabling a project. The
independent Go runtime authority also pins the exact dedicated listener
login, project and workspace. The authenticated mutation rechecks and locks
that authority before the event write, so operator scope revocation blocks
even a previously authenticated connection. No public caller can substitute
an ordinary key or access another project. Scope publication is only available
for the approved and pinned staging target through the operator preparation and
restricted publisher defined in OUTBOUND_MTLS_ROLLOUT.md. The listener trust,
public hostname, server certificate, dedicated service login and real
development website acceptance remain operator commissioning prerequisites.


### Client ownership and rotation

Use one shared TLS ingress hostname per deployment, not a paid per-customer
hostname. The sender owns and keeps its private key. Generate the client key
and CSR locally. The authenticated project preparation endpoint accepts either
a signed public CSR (managed issuance) or an already-issued single public
client-auth leaf (import). Never send a private key, arbitrary trust root or
certificate chain. Arbitrary self-signed client leaves do not gain trust.

Managed issuance accepts a public CSR only, without requested extensions, for
a maximum of 30 days bounded by the current paid authority and issuer CA
expiry. It returns the signed public leaf and the separate one-time send token.
The underlying client private key remains local to the sender. Each certificate
has a random serial, CA:false, clientAuth only, an opaque request ID as subject
and no requester-controlled SAN or extensions. The fingerprint, generation,
authority and expiry bind the token to the exact scoped project. The issuer
serial is included in the existing redacted credential audit, never private
material. Rotate by generating a new CSR/credential, switching clients and
revoking the old token. A certificate without its live bound token cannot admit
events, including on pre-existing TLS connections.

### Managed issuer infrastructure

The independent Go command `serve-mtls-issuer` has no application or Go
database access, public webhook route, proxy routing, or client key storage.
The optional development overlays
`docker-compose.coolify.staging.mtls-issuer.yml` and
`docker-compose.go-staging.mtls-issuer.yml` join a dedicated operator-created
internal Docker bridge named `hookstride-mtls-issuer-staging` (verify
`Internal:true`, no unrelated service). Only the Django API and the issuer
join this network. The issuer has no host ports and no Traefik router. A dedicated persistent replay
volume at `/var/lib/hookstride/mtls-dev/issuer/replay` must be mode 0700, owned
by UID 65532. Only this issuer receives a writable mount. Never scale or run
an overlapping issuer on another volume; the service takes an exclusive lock
and refuses to start if another process uses its replay volume. The bounded
opaque nonce files are exclusively created and fsynced before signing, retained
for 60 seconds (longer than signed command lifetime) and safely pruned. No
CSR, certificate, token or user information is written there. Keep the same
volume through restarts and do not delete it during an in-flight rollout. The
Django client uses the exact private alias `hookstride-mtls-issuer:8094`,
bounded total transport deadline and no environment proxy or redirects.

Commission a separate managed development CA (never production material)
once; only its short-lived online issuer private key is mounted at
`/run/mtls-issuer/issuer.key` in the isolated issuer container (read-only,
0600, readable by UID 65532). Keep the operator trust root offline if using
an intermediate. Its public issuer certificate is mounted separately in Django
to independently verify the receipt; the mTLS listener's approved CA bundle
must trust the managed CA. The issuer accepts only the published Ed25519 public
verifier derived for this separate purpose from the strong Django deployment
secret. Export exclusively the public verifier from the exact approved
Django runtime under the operator's local control, using:

```sh
python manage.py shell -c 'from apps.destinations.inbound_mtls_issuer import issuer_authorizer, _b64; print(_b64(issuer_authorizer().public_key().public_bytes_raw()))'
```

Save that public line into the operator-local `control-verifier` bind file;
do not print or extract the Django secret, CA key or customer key. Deploy the
three reviewed file binds from `/var/lib/hookstride/mtls-dev/issuer` only after
explicit approval; there is no user-facing feature toggle. The fixed issuer
endpoint verifies an independently scoped, short-lived (15 seconds) canonical
Ed25519 signed command, checks the CSR signature and allowable public key, denies
replays, shares no database and signs only the constrained leaf. Django
validates the returned leaf against the pinned public CA, exact CSR key, opaque
subject and expiry, and rechecks the original authenticated token freshness,
MFA/SAML, user's active account and exact workspace role and paid authority
before persisting the credential. Unavailable or unverifiable issuance returns 503 and never issues
a send token; no retry or fallback to uncontrolled CA trust. An orphan public
leaf after an interrupted issuance has no token and cannot admit events.

This is a source and isolated test implementation, not a live managed CA.
Before customer-facing availability verify the actual dedicated issuer and
listener topology, scoped grants, trusted CA and server identity, signed
disposable event acceptance, duplicate accounting, revocation and ordinary
route isolation. Do not add arbitrary client-supplied CAs to the global trust
bundle. Rotate the deployment CA and authorization verifier using reviewed
overlap/removal of old roots and bounded certificate lifetime; no key
material in repository, build, command arguments or logs.

Rotate by preparing a new leaf/token in the same eligible project, verifying
its dedicated listener acceptance, switching the client, then revoking the
old credential. The one-time token is a separate events-write audience and
is never readable again. No session credential or normal project API key can
replace it. A prepared receipt and fingerprint alone do not prove public TLS
readiness: the readiness field stays unavailable until the independently
commissioned listener, actual role/projection and real edge acceptance are
verified. Do not infer readiness from a healthy ordinary API or a configured
certificate file.

### Dev-only infrastructure overlay

The optional `docker-compose.go-staging.mtls.yml` overlays the accepted
registry Compose and uses the explicit `mtls-staging` profile. It is not part
of the default deployment. It uses only the existing control database and
API access bridge, requires a verified Go registry digest, read-only binds
for the three operator-provided PEM files, and exact dedicated SNI TCP
passthrough on a **separate** `mtls-dev-tcp` proxy entrypoint bound public
8443. The owner must explicitly commission only that proxy port (not change
ordinary 443 firewall or routers). No HTTP router/certificate header forwarding
and no direct service host port exposure. The server key must be mode 0600 readable by container uid 65532;
never commit, copy into an image or share real CA/private material.

The operator must first configure the existing ingress proxy's API bridge,
dedicated DNS name with raw TCP passthrough (a standard Cloudflare HTTP
proxy terminates TLS and therefore cannot provide this end-to-end client
certificate), deploy server certificate/CA trust, and globally configure the restricted
role mapping. The verified fleet owner automatically scopes current eligible
projects; the overlay does not grant privileges or confer commercial eligibility. The overlay does not grant database access or
enable a project. Configure the staging writer and authentication DSNs as
deployment-managed secrets and grant the auth login only USAGE on schema and
EXECUTE on the proof function signature
`lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)`.
The writer needs that EXECUTE grant plus the existing minimum durable
admission permissions; pin its login separately from the auth reader.
Verify the explicitly commissioned project has both login OIDs and exact
workspace, expiry and mode. Verify actual TLS before any public claim.

Enable the profile only after operator approval and review of network/DNS and
database role privileges. Then use the user-authorized isolated dev project to
prepare a public client leaf, one-time token, worker/receiver configuration
and exact stage command; verify accepted signed test event, missing/wrong
certificate and token denial, foreign project denial, revocation and no
ordinary ingress regression. Never enable this profile on the main release.


### Non-event public edge acceptance

After (and only after) the approved dedicated DNS, TCP passthrough, actual
server certificate, client trust roots and restricted database roles are
installed, run the following from an independent TLS client. Use a disposable
dev eligible paid-plan fixture with a projected active credential, a second valid leaf
from the **same trusted CA** which is not bound to that token, and a leaf signed
by an unrelated, deliberately untrusted test CA. Do not use customer certificates
or tokens. Keep all private key and token files mode 0600 and never place them in
a command argument, repository, build artifact or log.

```sh
python scripts/ops/mtls_staging_edge_probe.py --confirm-disposable-dev \
  --token-file /private/dev-fixture/token \
  --correct-cert /private/dev-fixture/client.pem \
  --correct-key /private/dev-fixture/client.key \
  --trusted-wrong-cert /private/dev-fixture/wrong.pem \
  --trusted-wrong-key /private/dev-fixture/wrong.key \
  --untrusted-cert /private/dev-fixture/untrusted.pem \
  --untrusted-key /private/dev-fixture/untrusted.key
```

The host, nonstandard development port 8443 and request path are fixed to the dedicated dev edge. The client
verifies the server DNS identity using its normal TLS trust roots. It requires
the exact Go JSON parser denial for an authenticated malformed request, the
exact API-key authorization denial for a wrong token or a separately trusted
but unbound certificate, actual TLS client-certificate handshake denials for
untrusted and missing certificates, and an unaffected ordinary dev Go health
endpoint. It leaves event intake/dispatch untouched (the attempted request
cannot parse), does not alter configuration or enable any flag, and does not
persist evidence or print secrets. Admission checks may make a bounded rate
counter observation. Network errors, generic HTTP failures or invalid server
identity are not positive client-certificate denial evidence.

A successful probe demonstrates the prepared edge and fixture binding, **not**
end-to-end accepted delivery or customer-facing runtime readiness. Separately
submit and verify an authorized signed disposable event and replay/idempotency
behavior, check cross-project denial, rotate a second credential, revoke the
first and verify that the old pair—including a reused TLS connection—is
rejected after the bounded projection window. For outbound, use the existing
filtered CONNECT topology and a disposable receiver with independent strict
client CA and server/DNS trust, verifying both signing protocols, certificate
replacement/expiry/revocation and no HTTP request body when TLS authentication
fails. A matching HTTP success alone is not proof of mutual authentication.
Until the live edge and authoritative generation/readback are separately
verified, continue to report preparation only. This procedure grants no
workspace commercial entitlement and introduces no workspace rollout allowlist.


### Bounded non-event edge and projection readiness (separate commissioning)

The additive authenticated control endpoint
`GET /control/v2/projects/{project_id}/mtls/inbound/readiness/` reports
`edge_attested`, `project_projected`, and each current scoped credential's
`projected` boolean. It does **not** expose an internal digest, database target,
allocation, other project or token. `funded_delivery_verified` is explicitly
false in this slice; the existing preparation endpoint's
`runtime_available:false` remains compatible with the released UI. A
non-event proof is not a delivery acceptance or receiver receipt.

Each dedicated TLS process creates an ephemeral Ed25519 keypair at startup.
Its public edge instance is the hex public key; the private signing key exists
only in that living process's memory. Its public edge header is emitted only *after* a real certificate/token binding
lookup and never on an ordinary API route, missing/untrusted certificate or
wrong token response. The existing actual non-event probe can optionally create
a two-minute signed edge lease after all its real positive and negative
network checks. Use a dedicated local Ed25519 attestation signing key file
(0600, never mounted in Django or the Go ingress); export only its raw public
verifier, base64url without padding, to `attestor-verifier` in the public
readiness directory. Pass `--attestation-key-file`, `--attestation-output` and the separately
verified, operator-owned `--ordinary-origin-ip` together to the existing
approved disposable probe. For this DEV same-IP topology only, the public
DNS-only A/AAAA result set must be exactly the single approved literal address
(duplicates of the same address are harmless; extra IPv4/IPv6 or variation
fails closed). The positive public DNS-connected TLS witness explicitly checks
its actual peer equals that approved IP, then a separately pinned direct
connection with the same fixed SNI and hostname certificate must return the same
living instance. All negative mTLS checks use the actual pinned peer. After
ordinary direct-denial and proxied checks, the DNS singleton is re-resolved
immediately before signing. The tool then additionally checks the exact ordinary
origin directly using ordinary SNI and literal IP/no SNI, both Go health and
Django control paths, expects explicit connection refusal/TLS denial or
403/421, never treats a timeout/untrusted certificate/ordinary 404 as proof,
and rechecks the normal proxied Go health and Django unauthenticated boundary.
The signed lease includes only the hashed origin identity and exact
host:port, not the underlying IP. The operator must independently verify the
ordinary Cloudflare origin record/host inventory corresponds to this same
public address; representative health/401 and direct-route checks do not
certify all Cloudflare policies or every HTTP router. Do not authorize a
separate-IP topology under this same-IP rehearsal contract. The tool atomically
replaces only the signed public evidence after the probe; it does not accept
a pasted status or instance ID from the CLI. Refresh under the separately
approved operator probe service, never as a customer request. The lease is
bounded to the exact dedicated dev host:8443 and live instance, and expires
fail-closed. Keep its verifier and output in
`/var/lib/hookstride/mtls-dev/readiness-public`, a directory containing public
attestation material only, mounted read-only in Django.

The same Go ingress process may serve a second private signed read endpoint
on internal port 8095, bound only to the unique private local address resolved
for its dedicated readiness-network alias (never a wildcard/fallback), with
its existing restricted authentication login, no public proxy router or host port. The dedicated external internal
Docker bridge `hookstride-mtls-readiness-staging` joins only Django and the
mTLS ingress; verify it is internal and isolated before setup. The
domain-separated signed control command proves the original exact current
Production workspace/project, allocation/epoch/handoff, and current bounded
credential generation/digests. An operator must explicitly install the dormant
`dataplane/inbound_mtls_readiness.sql` function after existing reviewed
delivery and mTLS schemas, and grant EXECUTE on
`check_inbound_mtls_readiness(uuid,uuid,uuid,uuid,bigint,uuid)` to the exact
restricted listener login only. The function returns a boolean, pins
session_user plus current listener/writer/publisher roles, target and project
allocation. It rejects role-membership assumptions, expired logins, inherited
or column-level table and sequence privileges to execute-only roles across all
non-system schemas, schema/database CREATE, grant-option drift, and execution
of unrelated SECURITY DEFINER functions. The writer may retain its required
Go data-plane authority, never unrelated application-schema grants. No
unexpected nonsuperuser may assume the listener or publisher via SET ROLE;
only the exact projects relation owner may assume the publisher for the
existing pinned configuration transaction. This is an observed SQL role posture,
not an attestation of host/container OS permissions or future grant changes.
It grants no table access. Individual credential proof reuses the
existing restricted certificate/token binding function and compares exact
workspace/project/environment/generation/internal digest before reporting
projection. No user-entered scope or arbitrary request header. The living process signs the canonical private receipt over the exact signed
request SHA-256 (including a unique request ID), target/scope and expiry with
its ephemeral private key. Django verifies that signature against the public
key from the fresh externally attested instance, never trusting an unsigned
HTTP reply or copied instance. It then revalidates
the original bearer/SAML/role, local allocation and credential scope after
the bounded read. A restart, expired edge lease, missing grant, stale scope or
unavailable private endpoint produces no positive readiness.

Source/test implementation only. No actual role, attestor, CA, private network,
DNS or listener is commissioned by this change. Actual funded disposable
acceptance/duplicate, foreign destination denial, revocation and receiver
verification remain necessary before declaring customer runtime availability.

A DNS-only dedicated hostname can expose the underlying ingress IP. Before
opening public TLS, independently prove the ordinary API cannot be reached
directly by bypassing Cloudflare (trusted actual peer allowlist or validated
origin authentication, never untrusted forwarded headers). Verify direct
ordinary SNI/IP denies while the normal proxied API remains healthy. If one
shared entrypoint cannot enforce these distinct authorities, use a separately
approved public IP/entrypoint and keep the ordinary origin firewall restrictive;
do not simply open ordinary HTTPS to all clients. The signed non-event lease
does not itself attest the edge firewall or funded delivery.

Development isolation uses this separate port specifically so the existing
ordinary 443 origin firewall stays unchanged. Production users commonly
expect a clean 443 endpoint and may block nonstandard ports; prefer a
separately protected public IP/entrypoint or verified per-router ordinary
Cloudflare-peer/origin-auth denial on shared 443. No extra IP purchase is
authorized. Commission actual direct denial and proxied health before any
DNS-only publication; the source fixture is not evidence of the live proxy.

Host-side secret and replay mounts are fixed under persistent
`/var/lib/hookstride/mtls-dev` (never an ephemeral /run host filesystem).
Container paths remain unchanged. Replay retention survives both container
restart and host reboot; never replace/delete the private nonce volume
during issuer deployment. The ordinary API never receives the CA private
key, server private key, attestor private key or customer private key. The
public attestation directory is mounted read-only in Django and atomically
refreshed by the protected operator probe. Certificate and verifier rotation
must use the ordinary approved dedicated service redeploy/renewal hook,
preserving the existing replay volume, rather than requiring customers to
change a configuration flag.

For a consolidated exact read-only preflight, owner-local protected material
preparation, one-time commissioning/refresh and rollback plan, see
[MTLS_DEV_COMMISSIONING.md](MTLS_DEV_COMMISSIONING.md). No live action is
performed by the source helper.
