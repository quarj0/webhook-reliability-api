# Optional isolated Check capture service

Do not configure a public route as part of rendering or local preflight.
`compose.yml` starts only the networkless launcher in a new project. It does
not create a Go relay, SDK sidecar, test receiver, database, or TLS listener.
Never import it into an existing Coolify app, attach it to an existing Docker
network, or reuse normal dev/prod storage or secrets. Prepare a distinct
commissioned disposable dev relay and receiver with the private Braintree
sandbox overlay and target safeguards in
[`BRAINTREE_SANDBOX_VERIFICATION.md`](../../docs/BRAINTREE_SANDBOX_VERIFICATION.md).

Coolify manages its own edge proxy. This Nginx file is a reference for a
separately approved dedicated first-party dev TLS edge, not a drop-in
Coolify router, label set, or shared proxy fragment. Do not apply it to the
Coolify-managed ingress or assign a public domain to this Compose service.
A dedicated edge must be verified to have the approved TLS route and local
Unix access without modifying an existing app. If that architecture is
unavailable, stop at the private preflight.

The inherited Go baseline and Braintree overlay still name shared external
erasure and dashboard networks. Apply `go-isolation-guard.compose.yml` as
the **last** Compose file for the new isolated Go relay project to replace
them with project-local internal networks. This guard is not part of the
standalone capture launcher `compose.yml`. Render with the isolated project
name, and run `python deployment/braintree-check/assert_isolated_compose.py`
from the repository to verify the dummy baseline and guarded shapes without
reading local deployment values. The actual runtime render must be checked
separately. Use a dedicated Docker daemon where `10.240.245.0/29` is free;
the worker's existing egress ACL requires that exact subnet.

## Preflight before HTTPS

1. From the approved dev host or a separate temporary Coolify app, prepare a
   private environment file with the seven variables required by the Compose
   template. The image must be a team-approved Hookstride launcher image
   pinned by digest from the reviewed revision, not a floating tag. Obtain
   the approved and actual target identity independently; both must equal the
   commissioned disposable dev target. Use one new path matching
   `/braintree-sandbox-check/[a-f0-9]{32}` and UTC expiry within 15 minutes.
2. Precreate distinct dedicated host directories for the capture and relay
   sockets. Confirm they are not symlinks, not world-accessible, contain no
   stale socket, and are not on default workload mounts. When the isolated Go
   relay is running, only its own socket should be in its dedicated directory.
   Make the relay-token file mode 0600 and readable by UID 65532. It goes only
   into the mount indicated by the template. The edge may connect only to the
   capture socket, must not write its directory, and must not get a relay or
   SDK mount. Give its dedicated worker only the necessary private group
   permission to connect. Confirm UID/GID mapping on the actual host.
3. Render with the explicit new project name and a private environment file:
   `docker compose --env-file PRIVATE_CONFIG -p TEMPORARY_PROJECT -f compose.yml --profile sandbox-check config --quiet`.
   Confirm network mode none, no ports or default network, no secrets in
   variables, no prior mounts, read-only root/relay mounts, and no automatic
   restart. Render does not prove that Unix permissions work.
4. Keep the edge disabled. Exercise the real local capture → relay → SDK
   sockets on a separate fixture runtime with synthetic SDK keys and an
   isolated database. Verify the byte-exact duplicate yields one receipt and
   event, one debit and one signed HTTPS delivery to the disposable receiver;
   confirm bad form, unsupported kind, altered path and wrong binding fail
   closed. Rehearse closing the launcher on expiry and removing only its
   owned socket. In the intended sandbox runtime, check mounts, ACLs, actual
   socket connectivity, and rejected synthetic unauthenticated requests
   without moving merchant secrets out of the SDK. Never test with a payment.
5. Only after preflight and authorization, render the Nginx server-body snippet
   privately as part of a **dedicated** first-party dev TLS edge. Match the
   identical cookie-free path in launcher and proxy, and substitute a clean
   absolute socket directory with no syntax characters. Leave other paths
   unavailable. Disable body/header/full URL logs, tracing, retries, buffering
   and inspection at every hop (including inherited telemetry and CDN). Run
   `nginx -t` privately before reloading; do not print config with `nginx -T`.
   The snippet includes no listener or certificate; if the approved proxy
   cannot reach the Unix mount or cannot disable telemetry, stop rather than
   publish a TCP workaround.

## Teardown

Close the public route first and verify the temporary path no longer reaches
the launcher. Remove the temporary Braintree sandbox webhook; stop and remove
only the temporary Compose project using the same project and file. Revoke
temporary tokens and sandbox credentials and remove the commissioned binding
using the approved private procedure. Verify no route, launcher, relay, or
SDK service remains, and remove only known stale sockets/files after their
owning services stop. Record only sanitized receipt/debit/delivery evidence
and teardown result. Do not log payloads, full paths, or credentials.
