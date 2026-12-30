#!/usr/bin/env python3
"""Read-only staging readiness evidence; this does not acquire a Coolify deployment fence."""
import json
import os
import re
import time
import urllib.request

from scripts import staging_api_release as slots
from scripts import staging_traefik_release as route
from scripts.staging_tcp_drain_evidence import release_lock, require_clean_route

ORIGIN = "https://coolify.hookstride.com/api/v1"
APPLICATIONS = {
    slots.PROJECT: "docker-compose.coolify.staging.yml",
    "7lbpuzmgtypztq60rzkofsjd": "docker-compose.go-staging.yml",
}
FINISHED = {"finished", "failed", "cancelled-by-user", "skipped"}
PENDING = {"queued", "in_progress"}
PAGE_SIZE = 25
MAX_ROWS = 1000
MAX_BYTES = 2 * 1024 * 1024
DEPLOYMENT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def read_json(path, token):
    request = urllib.request.Request(
        ORIGIN + path,
        headers={"Authorization": "Bearer " + token, "Accept": "application/json",
                 "Cache-Control": "no-cache"},
        method="GET",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), route.NoRedirect)
    with opener.open(request, timeout=5) as response:
        slots.require(response.status == 200, "Unexpected Coolify response.")
        data = response.read(MAX_BYTES + 1)
    slots.require(len(data) <= MAX_BYTES, "Coolify response exceeded evidence bounds.")
    return json.loads(data)


def application_id(app, uuid, compose):
    slots.require(isinstance(app, dict) and app.get("uuid") == uuid
                  and app.get("git_branch") == "backend-dev"
                  and app.get("docker_compose_location") in {compose, "/" + compose},
                  "Coolify did not identify the expected staging application.")
    settings = app.get("settings")
    slots.require(isinstance(settings, dict) and settings.get("is_auto_deploy_enabled") is False
                  and settings.get("is_preview_deployments_enabled") is False,
                  "Native staging auto or preview deployment is enabled or unverified.")
    value = app.get("id")
    slots.require(type(value) is int and value > 0, "Coolify application identity is unverified.")
    return str(value)


def stable_history(read, uuid, app_id):
    identities = {}
    total = None
    deadline = time.monotonic() + 30
    for offset in range(0, MAX_ROWS + 1, PAGE_SIZE):
        slots.require(time.monotonic() < deadline, "Staging deployment evidence timed out.")
        page = read(f"/deployments/applications/{uuid}?skip={offset}&take={PAGE_SIZE}")
        slots.require(isinstance(page, dict), "Unrecognized staging deployment history.")
        size, rows = page.get("count"), page.get("deployments")
        slots.require(type(size) is int and 0 <= size <= MAX_ROWS and isinstance(rows, list),
                      "Staging deployment inventory is unavailable or exceeds evidence bounds.")
        if total is None:
            total = size
        slots.require(size == total and len(rows) == min(PAGE_SIZE, total - offset),
                      "Staging deployment inventory changed or is incomplete.")
        for item in rows:
            slots.require(isinstance(item, dict) and str(item.get("application_id")) == app_id,
                          "Deployment history contains an unexpected application.")
            status = item.get("status")
            slots.require(isinstance(status, str), "Unknown staging deployment status.")
            slots.require(status not in PENDING, "A staging deployment is queued or running.")
            slots.require(status in FINISHED,
                          "Unknown staging deployment status.")
            identity = item.get("deployment_uuid")
            slots.require(
                isinstance(identity, str) and DEPLOYMENT_ID.fullmatch(identity)
                and identity not in identities, "Staging deployment history is ambiguous.",
            )
            identities[identity] = status
        if len(identities) == total:
            return identities
    raise slots.ReleaseError("Staging deployment inventory did not stabilize.")


def snapshot(read):
    out = {}
    for uuid, compose in APPLICATIONS.items():
        app_id = application_id(read(f"/applications/{uuid}"), uuid, compose)
        out[uuid] = (app_id, stable_history(read, uuid, app_id))
    slots.require(len({value[0] for value in out.values()}) == len(APPLICATIONS),
                  "Coolify presented ambiguous staging application identities.")
    return out


def observe(read, token):
    """Collect evidence under the staging release lock without writing remote or local state."""
    tls = route.topology()
    expected = route.read_route(route.ROUTE)
    require_clean_route(expected)
    active = route.slot_for(expected, tls)
    before = snapshot(read)
    # The existing direct check for the original API does not run any DDL.
    # For managed slots use the pure HTTP probe, not the slot-preparation helper.
    if active is None:
        route.check_candidate(None, token)
    else:
        route.wait(active, token, direct=True)
    route.wait(active, token)
    require_clean_route(expected)
    slots.require(snapshot(read) == before, "Coolify deployment activity changed during evidence.")
    slots.require(route.topology() == tls, "Staging topology changed during evidence.")
    require_clean_route(expected)
    return {
        "native_auto_and_preview_disabled": True,
        "no_visible_active_deployments_at_checks": True,
        "authenticated_django_and_go_probes_passed": True,
        "manual_api_exclusion_proven": False,
        "ci_fence_verified": False,
        "cutover_authorized": False,
    }


def main():
    try:
        slots.require(os.geteuid() == 0, "Use a private root operator session.")
        coolify = os.environ.get("HOOKSTRIDE_COOLIFY_EVIDENCE_READ_TOKEN")
        probe = os.environ.get("HOOKSTRIDE_PROBE_TOKEN")
        slots.require(all(v and len(v) <= 512 and v.isascii() and v.isprintable()
                          and not any(c.isspace() for c in v) for v in (coolify, probe)),
                      "Staging read-only and synthetic probe tokens are required.")
        with release_lock():
            result = observe(lambda path: read_json(path, coolify), probe)
        print(json.dumps(result, sort_keys=True))
    except slots.ReleaseError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("Staging readiness evidence unavailable; inspect private state.") from None


if __name__ == "__main__":
    main()
