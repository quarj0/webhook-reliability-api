# Staging API deployment integration

This is an operator-run real Django API rehearsal, not a public traffic switch.
The existing Coolify application remains authoritative until the real proxy
topology has been reviewed. The pinned infrastructure controller is
`5e299d81d2dffa7d340217bc6cd02d53ba3f4414`.
It deliberately only binds loopback. The separate reviewed Traefik adapter below
uses direct Docker-network backends and does not publish the loopback proxy.

## First acceptance

Use a private root session on the staging VPS with the reviewed application and
infrastructure checkouts. Check available CPU/RAM first; this runs two extra
API containers, not two full stacks. Never run against production.

    python3 scripts/staging_api_release.py inventory

This emits only staging API/router/network metadata, not environment values.
Use the actual proxy topology to design the stable public route adapter.

Before preparing slots, suspend the existing CI staging deploy job with
repository variable HOOKSTRIDE_STAGING_CUTOVER_REHEARSAL=true and disable
Coolify auto/manual deployment for the rehearsal window. Confirm no deployment
is running. The flag is an operator acknowledgement, not remote fencing proof.
Set HOOKSTRIDE_STAGE_GHCR_ENABLED=true for a subsequent reviewed CI build if
registry publication is not already enabled; use the verified artifact's
Django digest and revision, not an arbitrary tag. Pull that digest privately.

    python3 scripts/staging_api_release.py prepare --slot blue --baseline --deployments-fenced
    python3 scripts/staging_api_release.py prepare --slot green --image VERIFIED_DIGEST --revision VERIFIED_SHA --deployments-fenced

Both API slots use the current healthy staging API runtime overrides and its
existing Docker networks. No additional database, Redis, beat, Go or worker is
created. Runtime secrets are not printed or persisted in the repository.
Only ports 18081/18082 on localhost are published; no Traefik labels enable
public routing. Both images must pass migrate --check. If migrations are
required, stop and rehearse the reviewed expand migration against a disposable
copy, check compatibility of both API/worker versions, then apply under an
explicit release lock. No implicit DDL or automatic destructive rollback.

The private operator helper removes the need to sign in or create a reusable
Control API token. With both slots already prepared, both deployment paths
fenced, and the reviewed infrastructure commit present in your checkout:

    python3 -m scripts.staging_private_rehearsal --preflight --deployments-fenced
    python3 -m scripts.staging_private_rehearsal --infra-checkout /path/to/reviewed/infra --deployments-fenced

The preflight reads Docker metadata (including confirming distinct staging
and production database names) and checks migrations without creating any
account or changing any route. The private rehearsal creates a temporary
identity on the staging database with no workspace membership, unusable
password and a ten-minute credential. It verifies that exact identity on
both slots, runs blue → green → blue through the pinned controller, and
revokes and removes the identity on exit. The credential never goes to the
shell output, command arguments or files. Nothing routes public traffic.
If the private journal is pending, add `--recover` to the second command to
recover instead of switching. Keep both staging slots.

For the lower-level controller or the separately reviewed public rehearsal,
load a short-lived synthetic staging session token into
HOOKSTRIDE_PROBE_TOKEN without logging it. From the application checkout:

    python3 scripts/staging_api_release.py init --slot blue --infra-checkout /path/to/hookstride-infrastructure --deployments-fenced
    python3 scripts/staging_api_release.py switch --slot green --infra-checkout /path/to/hookstride-infrastructure --deployments-fenced
    python3 scripts/staging_api_release.py switch --slot blue --infra-checkout /path/to/hookstride-infrastructure --deployments-fenced
    python3 scripts/staging_api_release.py recover --infra-checkout /path/to/hookstride-infrastructure --deployments-fenced

The proxy listens only on 127.0.0.1:18080. Each switch requires three
authenticated readiness/profile passes through the reviewed controller. Its
durable journal blocks new switches on interruption; recover restores the
previous healthy slot. No automatic deletion or stopping of API containers,
no public DNS or route change. Retain both slots and private state for rollback.
If preparation fails, inspect the specifically named rehearsal slot privately;
do not remove the original Coolify API. After recording evidence, use the same controller and its clean-journal gate:

    python3 scripts/staging_api_release.py stop --infra-checkout /path/to/hookstride-infrastructure --deployments-fenced

After the controller exits and no pending journal remains, remove only the two
explicitly named rehearsal containers (not any Coolify service), then unset
the CI pause to resume ordinary staging rollout.

## Public staging route rehearsal

Only after the loopback rehearsal passes and ordinary deploys are fenced, use
the staging-only adapter. It inspects the original Django route, shared
network, existing TLS and middleware, Traefik file provider mount and Go
priority. It fails closed if the actual configuration differs from the
expected topology. It never edits the Coolify router or restarts Traefik.
The file-provider HTTPS router matches only api-dev.hookstride.com, at
priority 500 (above the original Django catchall, below both Go routes at 1000).
The original HTTP redirect and Go routes remain unchanged. The proxy talks
directly to named API slots on the same network, preserving the existing
trusted proxy path. The adapter does not add retry middleware or replay writes.

    python3 -m scripts.staging_traefik_release preflight

The proxy path may use Coolify's installer layout: UID 9999, group root,
mode 0700 under `/data/coolify`, on a root-controlled parent. Symlinks,
other non-root owners, and group/other-writable components remain rejected.
Do not change Coolify's directory ownership to satisfy this check.

When the original route, both candidates and independent synthetic traffic
are ready, start the external authenticated continuity probe from the
infrastructure repo, then:

    python3 -m scripts.staging_traefik_release switch --slot blue --deployments-fenced
    python3 -m scripts.staging_traefik_release switch --slot green --deployments-fenced
    python3 -m scripts.staging_traefik_release switch --slot blue --deployments-fenced

A single managed YAML file (JSON syntax) under the existing watched directory
selects the upstream; atomic replacement and an fsynced private journal
protect interrupted changes. The old route, candidate direct readiness,
authenticated public profile, exact slot response marker and the Go health
route must pass. If the switch fails, restore the previous file and verify
it. If the process is interrupted or rollback cannot be verified:

    python3 -m scripts.staging_traefik_release recover --deployments-fenced

If a previously accepted slot becomes unhealthy, an explicit emergency switch
or detach bypasses only the outgoing public health gate. The destination
(including the original Coolify API on detach) must pass direct verification
and the new public route must still pass authenticated and Go checks:

    python3 -m scripts.staging_traefik_release switch --slot blue --emergency --deployments-fenced
    python3 -m scripts.staging_traefik_release detach --emergency --deployments-fenced

Ordinary recover restores the previous route. If that destination is now
unhealthy, keep the pending journal and all containers. An operator can
explicitly finish the recorded replacement after it passes direct and public
checks, without replacing the journal with an unrelated transaction:

    python3 -m scripts.staging_traefik_release recover --complete-pending --deployments-fenced

Retain both slots and the original Coolify API during all operations. To
return to the existing Coolify route:

    python3 -m scripts.staging_traefik_release detach --deployments-fenced

Verify the original route with the external probe before cleanup. Never
resume ordinary Coolify redeploys or remove a slot while the managed public
route or either pending journal exists. A watched-file reload is not a
guarantee of availability; verify externally under real synthetic load.
Do not apply this to production.

## Release blockers

This is the actual-image/API integration and public staging adapter, not a full
zero-downtime deployment guarantee. External authenticated continuity,
accepted-event reconciliation, actual process-kill rehearsal on staging,
expand/contract migration and worker/scheduler rollout compatibility remain
explicit gates. The production Django and Go schemas must share the
existing VPS application database; do not create a second production app DB.
No migration or production activation is authorized by this rehearsal.
