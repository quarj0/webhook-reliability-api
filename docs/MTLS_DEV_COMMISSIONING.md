# One-time DEV mTLS commissioning (operator review only)

This is a **review-only commissioning plan**, not evidence that the dedicated
listener, CA, roles, DNS or issuer is deployed. It deliberately leaves normal
`https://api-dev.hookstride.com` port443 and every production resource unchanged.
No customer material or payment is required for source review. The later actual
commission uses an explicitly approved disposable eligible DEV workspace and
one separate funded acceptance witness.

## 1. Exact release and owner preflight

After the final reviewed DEV source has merged and the normal paired Django/Go
deployment is verified, obtain the immutable `hookstride-staging-images.json`
artifact from that exact successful hosted workflow. Keep the artifact locally;
the helper compares its revision and five immutable image references against
five exact running DEV roles (Go API, Django API, Go config-sync, Go egress,
Django egress), their actual immutable image configuration IDs and OCI revisions.
The container's declared image string alone is insufficient; the actual image ID
must match the independently inspected pinned registry digest. The exact network
attachments must also match the reviewed default Compose topology.

Run from the owner-approved DEV host, not production:

```sh
python scripts/ops/prepare_mtls_dev_commissioning.py \
  --repo /path/to/exact-reviewed-checkout \
  --revision <actual-merged-DEV-commit-SHA> \
  --manifest /private/path/hookstride-staging-images.json \
  --hostname <verified-DEV-hostname> \
  --origin <verified-public-DEV-origin-IP> \
  --target <verified-Go-staging-database-UUID>
```

The helper is read-only by default: exact clean checkout, actual local hostname
and origin interface, fixed existing DEV Coolify Django/Go project IDs and
container services, expected immutable registry image/OCI revisions, read-only
target UUID from the existing Go sync DB connection (exact
`hookstride_go_staging`, never prints DSN), existing Coolify HTTPS proxy binding
443, unavailable/unoccupied dedicated port8443, root-controlled persistent mount
parents and no unrelated dedicated network attachments. It fails closed if the
host is NATed/nonmatching, an active dedicated entrypoint already exists or any
identity is uncertain; do not force or bypass. It does **not** certify the actual
origin firewall or modify Docker or DNS.

To prepare the new local **disposable DEV** client CA, separate edge attestor
and public control verifier, rerun the above command with these additional
arguments (first create a private parent in your own home):

```sh
install -d -m0700 "$HOME/.config/hookstride"
# Add these two arguments to the complete preflight command above:
# --prepare-dir "$HOME/.config/hookstride/mtls-dev-material" --confirm-dev-material
```

The output must be a new owner-controlled private directory within the executing
owner's home, under a private 0700 parent, outside the source checkout. The
reserved persistent commissioning mount and its ancestors/descendants are
explicitly denied; this is local preparation, not installation. It contains newly generated distinct Ed25519 CA and attestor key
files (0600), their public material, the exact current DEV Django *public*
authorization verifier and an empty replay directory. No private key,
Django secret, DSN or token is printed. Nothing is deployed or overwritten.
If preparation stops, keep the incomplete private directory under the owner's
control; use a new directory only after inspecting the fixed error. Do not
blindly overwrite material or discard an existing issuer's replay volume.

In Coolify create a separate Git Docker Compose resource on the DEV host
with branch backend-dev and Compose location /docker-compose.mtls-dev-cert.yml.
Leave Domains empty. Set ACME_EMAIL and the runtime secret CF_DNS_API_TOKEN
(Cloudflare Zone DNS Edit and Zone Read scoped to hookstride.com only).
Keep the token out of build arguments. Deploy only after accepting the
Let's Encrypt subscriber agreement. DNS-01 creates temporary TXT records
and requires no public address record or Traefik change. Keep the resource
and its ACME volume for renewal. Do not attach the proxy directory or socket.
Check the service is healthy before starting the listener. The private
server directory is mounted read-only in the listener, which rechecks the
pair every minute. The dedicated client CA is provisioned separately.
If using a different certificate manager, disable this resource first.

Obtain a **separate** valid public serverAuth TLS certificate and matching
private key for exactly `mtls-dev.hookstride.com` through the owner-approved
certificate/DNS process. Do not reuse the ordinary production certificate
private key, and do not substitute a self-signed public server certificate.
The same helper can validate local cert/key identity, lifetime and private
permissions using `--server-cert /private/server.crt --server-key /private/server.key`
before installation; public trust is independently checked by the actual probe.

## 2. One approved infrastructure setup, persistent mounts

The following describes the **single separately approved** infrastructure
setup. It is not performed by the preflight/material helper. Establish only the
dedicated development resources; leave normal port443 unchanged.

* Create two dedicated internal Docker bridges
  `hookstride-mtls-issuer-staging` (only Django API and issuer) and
  `hookstride-mtls-readiness-staging` (only Django API and dedicated inbound
  listener). Verify `Internal:true`, exact members, no public route.
* Configure the existing trusted Coolify proxy's **new** TCP-only entrypoint
  `mtls-dev-tcp` on public8443, with exact SNI
  `HostSNI(mtls-dev.hookstride.com)` and TLS passthrough. No ordinary HTTP
  routers on this entrypoint, no Go service host ports, and no proxy certificate
  header emulation. Do not edit the existing 443 entrypoint or weaken its
  firewall/origin controls. Use the existing API-access bridge only for TLS
  passthrough.
* Configure one DNS-only A **or** AAAA address for
  `mtls-dev.hookstride.com`, exactly the separately verified same public DEV
  origin IP (no additional record for this rehearsal). Verify the actual
  ordinary proxied origin inventory independently; direct route probes are
  representative, not proof of every Cloudflare rule. The normal API remains
  proxied and direct ordinary origin access must fail.
* Establish fixed persistent root-controlled parent
  `/var/lib/hookstride/mtls-dev` (not ephemeral /run on the host), with
  root-controlled private subdirectories and the following file owners/modes.
  Install the locally prepared files once, using the exact reviewed host
  identities; **never print or paste a private key**.

| Persistent host path relative to /var/lib/hookstride/mtls-dev | Owner / mode |
|---|---|
| issuer/issuer.key | UID65532, 0600; mounted only in issuer |
| issuer/issuer.crt | root, 0644; public CA, mounted issuer and Django |
| issuer/control-verifier | root, 0644; public verifier, mounted issuer and listener |
| issuer/replay/ | UID65532, 0700, persistent writable directory only in issuer |
| server/server.key | UID65532, 0400; dedicated server TLS key only in listener |
| server/server.crt | UID65532, 0400; public server chain |
| listener/client-ca.crt | root, 0644; exact DEV trusted client CA bundle |
| attestor/attestor.key | dedicated protected owner probe UID, 0600, never service-mounted |
| readiness-public/ | dedicated protected probe owner, public evidence only, mode0755 for reader; mounted read-only in Django |
| readiness-public/attestor-verifier | public verifier, 0644 |
| readiness-public/edge-attestation.json | atomic public lease, 0644 (created by actual probe, not manually) |

Root-controlled parent directories must not be group/world-writable or
symlinks. Do not delete/recreate replay state across service or host restart;
issuer takes an exclusive lock on the same persistent volume and fails closed
if another process holds it. Only the issuer needs the writable nonce volume.
Do not mount the attestor private key into Django, Go issuer or ingress. Do not
store private material in Git, image, build artifacts, logs or CLI arguments.

The existing reviewed registry staging Compose overlays attach the fixed
issuer/listener/readiness infrastructure. After one-time approved provisioning,
include the exact reviewed overlay/mount topology in the ordinary managed
staging deployment pipeline; do not ask customers to toggle per-user
configuration or reinstall manually for each release. Certificate renewal and
Django verifier rotation must trigger the protected dedicated service reload
with the same persistent replay volume; usual API443 must remain unchanged.

## 3. Exact restricted DEV database authority

The operator's existing pinned staged fleet owner transaction derives runtime
scope automatically from the current authoritative paid Flex/Team/Custom
workspace and each eligible Production project. Never create paid authority,
configure individual customer allowlists or grant broad table privileges.

Install only the reviewed dormant
`dataplane/inbound_mtls_readiness.sql` after the exact reviewed mTLS/delivery
authority schema, on the verified DEV Go target. Existing staging roles must
be distinct and current: trusted publisher, dedicated authentication listener,
dedicated durable intake writer, and independently existing delivery worker.
Use the existing deployment-managed private DSNs; no passwords in chat,
command args or output. Apply the existing reviewed restricted Go runtime
grants, not broad `GRANT ALL`. The publisher (owner assumption only) receives
execute-only on:

- `publish_mtls_delivery_projection(uuid,uuid,uuid,uuid,bytea,timestamptz,bytea)`
- `tombstone_required_mtls_delivery(uuid,uuid,uuid,uuid)`
- `publish_inbound_mtls_binding(uuid,uuid,bytea,bytea,bytea,uuid,timestamptz)`
- `revoke_missing_inbound_mtls_bindings(uuid,uuid,bytea[])`

The dedicated listener login receives schema USAGE and execute-only on:

- `lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)`
- `check_inbound_mtls_readiness(uuid,uuid,uuid,uuid,bigint,uuid)`

The dedicated writer receives the existing minimum reviewed durable admission
grants plus the exact lookup EXECUTE. No grant option, no role assumption or
cross-schema direct/column/sequence/privileged definer access, no unexpected
non-superuser assuming listener/publisher. The exact projects relation owner
alone may assume the publisher for the pinned configuration transaction.
Verify the actual role OIDs and scope/target; the protected readiness function
rejects broader drift. Configure the development global publisher/listener/
writer login mapping only once. No real grant, secret operation or DDL is
performed by the helper.

## 4. Actual isolated edge proof and protected refresh

Prepare an owner-approved disposable eligible DEV workspace/project, not a
real customer, without creating a payment or changing entitlement implicitly.
On the test sender, generate the client private key and CSR locally. Upload
only the CSR through the role-checked API; save the returned public leaf and
one-time `whmtls_` token to local private files. Keep private key/token files
0600 and never transfer them to Django, Go, git or chat.

Once the actual dedicated infrastructure is ready, use the existing operator
probe on an independently connected approved test host, with the correct
fixture cert/key/token, same-trusted-CA unrelated leaf and separately untrusted
leaf. The following placeholders are **paths/identities, not secrets**.

```sh
python scripts/ops/mtls_staging_edge_probe.py --confirm-disposable-dev \
  --token-file /private/fixture/token \
  --correct-cert /private/fixture/client.crt --correct-key /private/fixture/client.key \
  --trusted-wrong-cert /private/fixture/wrong.crt --trusted-wrong-key /private/fixture/wrong.key \
  --untrusted-cert /private/fixture/untrusted.crt --untrusted-key /private/fixture/untrusted.key \
  --ordinary-origin-ip <exact-approved-DEV-public-origin-IP> \
  --attestation-key-file /var/lib/hookstride/mtls-dev/attestor/attestor.key \
  --attestation-output /var/lib/hookstride/mtls-dev/readiness-public/edge-attestation.json
```

The probe requires exact public DNS singleton, verifies actual TLS peers and
same live process key on normal DNS and pinned direct8443, requires signed
fixture invalid-body denial plus wrong cert/key negative cases, directly
checks ordinary Go/Django 443 routes using ordinary SNI and literal IP/no SNI,
then normal proxied health and unauthenticated boundary. Unexpected DNS/peer,
untrusted server, timeout, 404 or an ordinary route success **does not**
attest. A silently dropped direct443 connection or NAT topology requires a
separately verified origin policy, never a firewall relaxation to make a test
pass. The probe writes only a short-lived public signed lease after exact
evidence; no actual event is accepted.

For ongoing readiness, use the protected dedicated owner probe service with
the exact reviewed local script and pre-provisioned pinned dependency
environment. Run as the dedicated probe account, not Django/Go; read-only
private fixture/attestor files, writable readiness-public directory only,
NoNewPrivileges, PrivateTmp, ProtectSystem=strict, UMask=0077, bounded
execution deadline and no overlapping runs. Refresh about once per minute
(lease 120 seconds). No credentials as environment values, command strings
or service logs. On failure the lease expires; do not fabricate or extend it.
Operator fixture certificate/token rotation is an independently approved
local secret lifecycle, not a customer switch.

Finally obtain explicit approval for one actual funded disposable acceptance
and same idempotency duplicate, receiver proof, exact foreign scope rejection,
and revocation including the pre-existing TLS connection. Verify exactly one
funded debit, no ordinary API regression, and correct signed receipt. Until
that actual witness, `funded_delivery_verified:false` and the legacy
`runtime_available:false` remain truthful: non-event/project projection
readiness is not an advertised funded delivery capability.

## 5. Rollback and production boundary

Before changing the proxy, retain its reviewed exact config and ordinary443
firewall state. If dedicated setup fails, remove/disable only the new DEV
8443 entrypoint and stop the dedicated issuer/listener after operator approval;
leave ordinary Go/Django routers, ports, firewall, credentials and DB untouched.
Keep the persistent CA/replay/attestor material protected for inspection and
avoid broad DB/schema/role cleanup. Let the proof lease expire; revoke only
explicitly approved disposable test credentials if needed. Verify ordinary
proxied Go health and Django authentication boundary remain unchanged.

Production clean 443 on `mtls.hookstride.com` is a separate topology review:
either a separately protected public IP/entrypoint or verified exact
Cloudflare peer/origin-auth denial for **all** ordinary routers on shared443.
No public DNS, firewall, certificate/CA, role, paid activation, production
traffic or additional spend is authorized by this runbook.
