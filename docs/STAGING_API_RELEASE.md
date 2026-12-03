# Staging API deployment integration

This is an operator-run real Django API rehearsal, not a public traffic switch.
The existing Coolify application remains authoritative until the real proxy
topology has been reviewed. The pinned infrastructure controller is
`263c625f320079f153a92c9330e9df3c54143039`.
It deliberately only binds loopback. Do not publish its port or replace a
Traefik route until a reviewed adapter preserves trusted proxy/client address,
HTTPS headers, route priority, /go routing, and rollback.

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

In that root session load a short-lived synthetic staging session token into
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

## Release blockers

This is the actual-image/API integration step, not a full zero-downtime
deployment guarantee. Public Traefik adapter, external authenticated
continuity/accepted-event reconciliation, actual process-kill rehearsal on
staging, expand/contract migration and worker/scheduler rollout compatibility
remain explicit gates. The production Django and Go schemas must share the
existing VPS application database; do not create a second production app DB.
No migration or production activation is authorized by this rehearsal.
