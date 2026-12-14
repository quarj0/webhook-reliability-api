#!/usr/bin/env python3
"""Guarded staging-only Traefik route switch. Retain the original Coolify API and both slots."""
import argparse
import fcntl
import ipaddress
import json
import os
import stat
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.error import URLError

from scripts import staging_api_release as slots

HOST = slots.HOST
RULE = f"Host(`{HOST}`) && PathPrefix(`/`)"
PRIORITY = 500
ROUTER = "hookstride-staging-api-cutover"
HEADER = "X-Hookstride-Cutover-Slot"
COOLIFY_DATA = Path("/data/coolify")
COOLIFY_UID = 9999
DIRECTORY = COOLIFY_DATA / "proxy/dynamic"
ROUTE = DIRECTORY / (ROUTER + ".yaml")
JOURNAL = slots.STATE / "traefik.pending.json"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def labels(data):
    return {k.lower(): v for k, v in (data["Config"].get("Labels") or {}).items()}


def router_tls(source):
    data = labels(source)
    router = "traefik.http.routers.https-0-" + slots.PROJECT + "-api-"
    prefixes = [k[:-5] for k, v in data.items()
                if k.startswith(router) and k.endswith(".rule") and v == RULE]
    slots.require(len(prefixes) == 1, "Unexpected Django HTTPS route.")
    prefix = prefixes[0]
    slots.require(data.get(prefix + ".entrypoints", "").lower() == "https",
                  "Unexpected Django HTTPS entrypoint.")
    slots.require(data.get(prefix + ".middlewares") == "gzip-no-media",
                  "Unexpected Django HTTPS middleware.")
    slots.require(data.get("traefik.docker.network") == slots.PROJECT,
                  "Unexpected Django proxy network.")
    priority = int(data.get(prefix + ".priority", "0")) or len(RULE)
    slots.require(0 < priority < PRIORITY, "Existing Django priority conflicts with adapter.")
    tls = {}
    for key, value in data.items():
        if key == prefix + ".tls.certresolver":
            tls["certResolver"] = value
        elif key == prefix + ".tls.options":
            tls["options"] = value if value == "default" or "@" in value else value + "@docker"
        elif key == prefix + ".tls":
            slots.require(value.lower() == "true", "Django TLS is not enabled.")
        elif key.startswith(prefix + ".tls."):
            raise slots.ReleaseError("Unexpected Django TLS configuration.")
    slots.require(data.get(prefix + ".tls", "").lower() == "true" or tls,
                  "Cannot establish existing Django TLS configuration.")
    return tls


def require_proxy_directory(directory):
    # The official installer owns the private Coolify subtree as 9999:root.
    # Trust only that exact layout (or root) and reject links on the full path.
    for path in (*reversed(directory.parents), directory):
        info = path.lstat()
        root_owned = info.st_uid == 0 and not info.st_mode & 0o022
        coolify_owned = (
            path.is_relative_to(COOLIFY_DATA)
            and info.st_uid == COOLIFY_UID
            and info.st_gid == 0
            and stat.S_IMODE(info.st_mode) == 0o700
        )
        slots.require(
            stat.S_ISDIR(info.st_mode) and (root_owned or coolify_owned),
            "Proxy path must use private Coolify ownership or be root-controlled.",
        )


def topology():
    # Original router identity is required even if its inactive API has failed.
    source = slots.live_source(require_healthy=False)
    tls = router_tls(source)
    proxy = slots.inspect("container", "coolify-proxy")
    slots.require(proxy["State"]["Running"], "Coolify proxy is not running.")
    slots.require(slots.PROJECT in proxy["NetworkSettings"]["Networks"],
                  "Proxy does not share the staging API network.")
    mounts = proxy["Mounts"]
    slots.require(any(m["Source"] == "/data/coolify/proxy" and m["Destination"] == "/traefik"
                      for m in mounts), "Unexpected proxy configuration mount.")
    args = proxy["Config"].get("Cmd") or []
    directories = [a.split("=", 1)[1].rstrip("/") for a in args
                   if a.lower().startswith("--providers.file.directory=")]
    slots.require(directories == ["/traefik/dynamic"], "Verify the file provider directory.")
    slots.require(not any(a.lower() == "--providers.file.watch=false" for a in args),
                  "File-provider watch is disabled.")
    require_proxy_directory(DIRECTORY)
    go = slots.docker("ps", "--filter", "label=com.docker.compose.project="
                      "7lbpuzmgtypztq60rzkofsjd", "--filter",
                      "label=com.docker.compose.service=go-api", "-q").decode().split()
    slots.require(len(go) == 1, "Expected one staging Go API.")
    go_labels = labels(slots.inspect("container", go[0]))
    for route in ("hookstride-go-staging-api", "hookstride-go-staging-ingress"):
        prefix = "traefik.http.routers." + route
        slots.require(go_labels.get(prefix + ".priority") == "1000"
                      and go_labels.get(prefix + ".rule", "").startswith(f"Host(`{HOST}`)"),
                      "Go route priority or hostname changed.")
    return tls


def route_config(slot, tls):
    target = slots.slot_name(slot)
    return json.dumps({"http": {
        "routers": {ROUTER: {
            "rule": RULE, "priority": PRIORITY, "entryPoints": ["https"],
            "tls": tls, "service": ROUTER,
            "middlewares": ["gzip-no-media@docker", ROUTER],
        }},
        "services": {ROUTER: {"loadBalancer": {
            "passHostHeader": True, "servers": [{"url": f"http://{target}:8000"}],
        }}},
        "middlewares": {ROUTER: {"headers": {"customResponseHeaders": {HEADER: slot}}}},
    }}, sort_keys=True, indent=2) + "\n"


def read_route(path):
    slots.require(not path.is_symlink(), "Refusing linked route file.")
    return path.read_text() if path.exists() else None


def write_route(path, content, *, mode=0o644):
    if content is None:
        path.unlink(missing_ok=True)
    else:
        # Temporary filename is not a supported dynamic config suffix.
        fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as tmp:
                tmp.write(content)
                tmp.flush()
                os.fchmod(tmp.fileno(), mode)
                os.fsync(tmp.fileno())
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def slot_for(content, tls):
    if content is None:
        return None
    for slot in ("blue", "green"):
        if content == route_config(slot, tls):
            return slot
    raise slots.ReleaseError("Unknown managed route contents; manual reconciliation required.")


def probe(origin, path, token, expected, *, direct=False):
    headers = {"Accept": "application/json", "Cache-Control": "no-cache", "Connection": "close"}
    if direct:
        headers.update({"Host": HOST, "X-Forwarded-Proto": "https"})
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(origin + path, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    with opener.open(request, timeout=3) as response:
        slots.require(response.status == 200 and response.headers.get(HEADER) == expected,
                      "Unexpected response or route marker.")
        if token:
            data = json.loads(response.read(65537))
            user = data.get("user") if isinstance(data, dict) else None
            email = user.get("email") if isinstance(user, dict) else None
            slots.require(isinstance(email, str) and bool(email.strip()),
                          "Authenticated probe did not return a profile.")


def wait(slot, token, *, direct=False):
    origin = f"http://127.0.0.1:{slots.slot_port(slot)}" if direct else f"https://{HOST}"
    expected = None if direct else slot
    deadline = time.monotonic() + 35
    consecutive = 0
    while time.monotonic() < deadline:
        try:
            probe(origin, "/ready/", None, expected, direct=direct)
            probe(origin, "/control/v1/me/", token, expected, direct=direct)
            if not direct:
                # A higher-priority Go route must not carry the Django marker.
                probe(origin, "/go/health/", None, None)
            consecutive += 1
            if consecutive == 3:
                return
        except (URLError, OSError, ValueError, slots.ReleaseError):
            consecutive = 0
        time.sleep(0.5)
    raise slots.ReleaseError("Readiness, authenticated profile or Go route gate did not stabilize.")


def check_candidate(slot, token):
    if slot is None:
        # Detach targets the original Coolify API, not the current public route.
        source = slots.live_source()
        address = ipaddress.IPv4Address(
            source["NetworkSettings"]["Networks"][slots.PROJECT]["IPAddress"]
        )
        slots.require(address.is_private and not address.is_loopback,
                      "Unexpected original API address.")
        origin = f"http://{address}:8000"
        probe(origin, "/ready/", None, None, direct=True)
        probe(origin, "/control/v1/me/", token, None, direct=True)
        return
    slots.check_slot(slot)
    data = slots.inspect("container", slots.slot_name(slot))
    slots.require(slots.PROJECT in data["NetworkSettings"]["Networks"],
                  "Slot is not attached to Traefik's staging network.")
    wait(slot, token, direct=True)


class Transaction:
    def __init__(self, route, journal, tls, check, accept):
        self.route, self.journal, self.tls = route, journal, tls
        self.check, self.accept = check, accept

    def recover(self, *, complete=False):
        raw = read_route(self.journal)
        if raw is None:
            slots.require(not complete, "No pending transaction to complete.")
            self.accept(slot_for(read_route(self.route), self.tls))
            return
        state = json.loads(raw)
        slots.require(isinstance(state, dict) and set(state) == {"version", "old", "new"}
                      and type(state["version"]) is int and state["version"] == 1
                      and state["old"] != state["new"], "Invalid cutover journal.")
        old = slot_for(state["old"], self.tls)
        new = slot_for(state["new"], self.tls)
        slots.require(read_route(self.route) in (state["old"], state["new"]),
                      "Managed route changed during interrupted cutover.")
        destination = new if complete else old
        self.check(destination)
        write_route(self.route, state["new"] if complete else state["old"])
        self.accept(destination)
        write_route(self.journal, None)

    def switch(self, target, *, emergency=False):
        slots.require(read_route(self.journal) is None, "Recover interrupted cutover first.")
        previous = read_route(self.route)
        old = slot_for(previous, self.tls)
        candidate = route_config(target, self.tls) if target is not None else None
        if candidate == previous:
            self.accept(old)
            return
        if not emergency:
            self.accept(old)
        # Both a slot and the original API must be directly verified before switching.
        self.check(target)
        write_route(self.journal, json.dumps({"version": 1, "old": previous, "new": candidate}),
                    mode=0o600)
        try:
            write_route(self.route, candidate)
            self.accept(target)
        except Exception:
            try:
                self.recover()
            except Exception:
                raise slots.ReleaseError("Rollback failed. Keep all slots; run recover.") from None
            raise slots.ReleaseError("Switch rejected; previous route restored.") from None
        write_route(self.journal, None)


def prepare_inactive(target, image, revision, token):
    """Prepare an empty inactive slot; caller owns the staging release lock."""
    name = slots.slot_name(target)
    slots.require(
        read_route(JOURNAL) is None, "Recover interrupted public cutover first.",
    )
    slots.require(
        read_route(slots.STATE / "proxy/cutover.pending.json") is None,
        "Recover interrupted loopback cutover first.",
    )
    tls = topology()
    previous = read_route(ROUTE)
    active = slot_for(previous, tls)
    slots.require(active is not None, "No verified managed staging route is active.")
    slots.require(target != active, "Cannot prepare the active staging slot.")
    existing = slots.docker("ps", "-a", "--filter", f"name=^/{name}$", "-q")
    slots.require(not existing.strip(), "Inactive staging slot is occupied; do not remove it here.")
    check_candidate(active, token)
    wait(active, token)
    slots.require(topology() == tls and read_route(ROUTE) == previous,
                  "Staging route or proxy topology changed during verification.")
    slots.require(
        read_route(JOURNAL) is None
        and read_route(slots.STATE / "proxy/cutover.pending.json") is None,
        "Cutover journal appeared during verification; inspect private state.",
    )
    slots.prepare(target, image, revision, baseline=False)
    slots.require(read_route(ROUTE) == previous,
                  "Staging route changed during preparation; inspect slots privately.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("preflight", "switch", "detach", "recover", "prepare-inactive"),
    )
    parser.add_argument("--slot", choices=("blue", "green"))
    parser.add_argument("--image")
    parser.add_argument("--revision")
    parser.add_argument("--deployments-fenced", action="store_true")
    parser.add_argument("--emergency", action="store_true",
                        help="Allow switching away from an unhealthy public route")
    parser.add_argument("--complete-pending", action="store_true",
                        help="Explicitly complete the verified pending destination")
    args = parser.parse_args()
    if args.emergency and args.action not in {"switch", "detach"}:
        parser.error("--emergency is only valid with switch or detach")
    if args.complete_pending and args.action != "recover":
        parser.error("--complete-pending is only valid with recover")
    if (args.action == "prepare-inactive") != bool(args.image and args.revision):
        parser.error("prepare-inactive requires both --image and --revision")
    if args.action != "prepare-inactive" and (args.image or args.revision):
        parser.error("--image and --revision are only valid with prepare-inactive")
    try:
        slots.require(os.geteuid() == 0, "Use a private root operator session.")
        if args.action == "preflight":
            topology()
            print("Staging Traefik file provider, TLS, Django and Go routing verified.")
            return
        slots.require(args.deployments_fenced, "Suspend CI and Coolify deployments first.")
        token = os.environ.get("HOOKSTRIDE_PROBE_TOKEN")
        slots.require(token and not any(c in token for c in "\r\n"), "Synthetic token required.")
        slots.require((args.action in {"switch", "prepare-inactive"}) == bool(args.slot),
                      "Specify a slot for switch or prepare-inactive only.")
        slots.STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        stat = slots.STATE.stat()
        slots.require(not slots.STATE.is_symlink() and stat.st_uid == 0
                      and not stat.st_mode & 0o077, "Private root state required.")
        with (slots.STATE / "release.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.action == "prepare-inactive":
                prepare_inactive(args.slot, args.image, args.revision, token)
                return
            tls = topology()
            if args.action != "recover":
                slots.require(not (slots.STATE / "proxy/cutover.pending.json").exists(),
                              "Recover the loopback cutover before switching public traffic.")
            tx = Transaction(ROUTE, JOURNAL, tls, lambda slot: check_candidate(slot, token),
                             lambda slot: wait(slot, token))
            if args.action == "recover":
                tx.recover(complete=args.complete_pending)
            else:
                tx.switch(args.slot, emergency=args.emergency)
        print("Staging route verified. Retain all API containers until drain is proven.")
    except slots.ReleaseError as exc:
        parser.exit(1, str(exc) + "\n")
    except Exception:
        # The private Docker inspect output and authenticated responses must never be logged.
        parser.exit(1, "Staging route operation failed; inspect private state before retrying.\n")


if __name__ == "__main__":
    main()
