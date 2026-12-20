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

## Alternative when the current Docker daemon already uses the subnet

Use the separate daemon procedure above unless the operator has approved
same-daemon isolation and can choose a fresh RFC1918 IPv4 /29. A separate
Coolify app does not itself isolate networks, local image tags, or the
daemon's control plane. Do not use this option if root/Docker access to the
host is shared with untrusted workloads.

From the exact reviewed source **on the server**, privately stage a trusted
checkout or bundle that untrusted users cannot edit, then run the read-only
preflight. Replace both example values with an independently selected
unused sandbox-only name and non-overlapping private /29:

```sh
sudo python3 deployment/braintree-check/prepare_shared_daemon.py \
  --maintenance-serialized \
  --project hs-bt-check-rehearsal --subnet PRIVATE_IPV4_CIDR_29
```

Hold the approved maintenance/writer lock for the full preflight, including
dry-run, and ensure Docker restart or reconfiguration cannot run concurrently.
`--maintenance-serialized` is an operator attestation, not a lock the script
acquires. If an unexpected dockerd stop races the initial socket connection,
systemd may still activate its listener. The script rejects a changed boot
identity, daemon PID or process start time across the inventory snapshots
rather than trusting the replacement. It cannot eliminate the initial race;
skip preflight if host lifecycle cannot be serialized.

It verifies the running root-owned local Docker socket/systemd daemon and
host network namespace, rejects overlaps with Docker networks, the daemon's
explicitly configured default IPv4 pools, or host routes, and rejects name
and image collisions. It refuses missing or malformed pool inventory. The tool
runs only sanitized inventory commands and a dummy Compose
render. It does not dump container environments or accept an exported/stale
inventory. Host output is only a pass or refusal. Do not remote-forward the
socket or run it inside a different VM/container. If it refuses, do not
bypass the checks.

For a local package, rerun under the approved deployment writer lock with
`--output /PRIVATE_ROOT/NEW_DIRECTORY` (an absent path under a root-owned
non-writable-by-others parent). This writes only the private Squid build
input and fourth Compose overlay, with unique local image tags. Load the
fourth file last, **after** the Go isolation guard; use the exact same project
name. Nothing is reserved by preflight: keep the lock, recheck the live
inventory immediately before any separately approved resource creation, and
stop if anything changed. Reserve no port in this procedure. Before HTTPS,
verify real private Squid build/config, two Unix hops, intended egress and
wrong-source/non-HTTPS/private-destination denials on the isolated fixture
scope. The public route and all existing apps remain untouched.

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
