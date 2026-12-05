#!/usr/bin/env python3
"""Read-only staging evidence: observe TCP sockets to the inactive Django API."""
import argparse
import fcntl
import os
import re
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from scripts import staging_api_release as slots
from scripts import staging_traefik_release as route

PORT = 8000
MIN_ZERO_SECONDS = 30.0
SAMPLE_INTERVAL = 2.0
MAX_GAP = 5.0
MAX_WINDOW = 60.0
HEX_ID = re.compile(r"[0-9a-f]{64}")
STATES = {f"{state:02X}" for state in range(1, 14)}
LISTEN, TIME_WAIT = "0A", "06"


def parse_tcp(content, address_width):
    rows = content.splitlines()
    slots.require(bool(rows), "Missing TCP table header.")
    header = rows[0].split()
    slots.require(len(header) >= 4 and header[:2] == ["sl", "local_address"]
                  and header[2] in {"rem_address", "remote_address"} and header[3] == "st",
                  "Unexpected TCP table header.")
    address = re.compile(rf"[0-9A-F]{{{address_width}}}:[0-9A-F]{{4}}")
    live = listeners = 0
    for row in rows[1:]:
        fields = row.split()
        slots.require(len(fields) >= 10 and re.fullmatch(r"[0-9]+:", fields[0])
                      and address.fullmatch(fields[1]) and address.fullmatch(fields[2])
                      and fields[3] in STATES, "Unexpected TCP table row.")
        if int(fields[1].rsplit(":", 1)[1], 16) != PORT:
            continue
        if fields[3] == LISTEN:
            listeners += 1
        elif fields[3] != TIME_WAIT:
            live += 1
    return live, listeners


def identity(slot):
    name = slots.slot_name(slot)
    listed = slots.docker("ps", "-a", "--no-trunc", "--filter", f"name=^/{name}$", "-q")
    ids = listed.decode("ascii").split()
    slots.require(len(ids) == 1 and HEX_ID.fullmatch(ids[0]), "Slot identity is ambiguous.")
    data = slots.inspect("container", ids[0])
    config, state, host = data["Config"], data["State"], data["HostConfig"]
    networks = set(data["NetworkSettings"]["Networks"])
    labels = route.labels(data)
    slots.require(data["Id"] == ids[0] and data["Name"] == "/" + name
                  and labels.get(slots.MARKER) == slot and labels.get("traefik.enable") == "false"
                  and not any(key.startswith("traefik.") and key != "traefik.enable"
                              for key in labels)
                  and config.get("Cmd") == slots.COMMAND and not config.get("Entrypoint")
                  and not data.get("Mounts") and not host.get("Privileged"),
                  "Unexpected API slot identity or routing labels.")
    slots.require(host.get("PortBindings") ==
                  {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(slots.slot_port(slot))}]}
                  and slots.PROJECT in networks and networks <= slots.NETWORKS
                  and host.get("NetworkMode") in networks
                  and not host.get("PublishAllPorts"), "Unexpected slot exposure or network.")
    pid, started = state.get("Pid"), state.get("StartedAt")
    slots.require(state.get("Running") and not state.get("Paused") and not state.get("Restarting")
                  and type(pid) is int and pid > 1 and isinstance(started, str) and started,
                  "Slot process is not unambiguously running.")
    return ids[0], pid, started


def read_at(directory, path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_CLOEXEC, dir_fd=directory),
                   encoding="ascii") as stream:
        result = stream.read(4 * 1024 * 1024 + 1)
    slots.require(len(result) <= 4 * 1024 * 1024, "TCP table exceeds observation limit.")
    return result


def count_connections(pid, expected_namespace=None):
    proc = os.open(f"/proc/{pid}", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        ns = os.stat("ns/net", dir_fd=proc)
        host = os.stat("/proc/self/ns/net")
        namespace = ns.st_dev, ns.st_ino
        slots.require(namespace != (host.st_dev, host.st_ino)
                      and expected_namespace in (None, namespace),
                      "Slot network namespace changed or is shared with the host.")
        parts = [parse_tcp(read_at(proc, path), width) for path, width in
                 (("net/tcp", 8), ("net/tcp6", 32))]
        after = os.stat("ns/net", dir_fd=proc)
        slots.require(namespace == (after.st_dev, after.st_ino)
                      and any(listeners for _, listeners in parts),
                      "Slot namespace changed or has no API listener.")
        return sum(live for live, _ in parts), namespace
    finally:
        os.close(proc)


def require_clean_route(expected):
    slots.require(
        route.read_route(route.JOURNAL) is None
        and route.read_route(slots.STATE / "proxy/cutover.pending.json") is None,
        "A staging cutover journal exists.",
    )
    slots.require(route.read_route(route.ROUTE) == expected, "Managed staging route changed.")


@contextmanager
def release_lock():
    state = slots.STATE.lstat()
    slots.require(stat.S_ISDIR(state.st_mode) and state.st_uid == 0
                  and not state.st_mode & 0o077, "Private staging release state required.")
    path = slots.STATE / "release.lock"
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        slots.require(stat.S_ISREG(info.st_mode) and info.st_uid == 0
                      and not info.st_mode & 0o022, "Untrusted staging release lock.")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def observe(slot, token):
    """Observe one fixed inactive slot with the shared lock already held."""
    slots.slot_name(slot)
    tls = route.topology()
    expected = route.read_route(route.ROUTE)
    require_clean_route(expected)
    peer = route.slot_for(expected, tls)
    slots.require(peer is not None and peer != slot, "No verified managed route to the peer slot.")
    old, active = identity(slot), identity(peer)
    slots.require(old[0] != active[0] and old[1] != active[1], "Slots share a process identity.")
    route.wait(peer, token, direct=True)
    route.wait(peer, token)
    require_clean_route(expected)
    started, previous, count, namespace = time.monotonic(), None, 0, None
    while True:
        require_clean_route(expected)
        slots.require(identity(slot) == old and identity(peer) == active, "Slot identity changed.")
        live, namespace = count_connections(old[1], namespace)
        require_clean_route(expected)
        now = time.monotonic()
        slots.require(now - started <= MAX_WINDOW
                      and (previous is None or now - previous <= MAX_GAP),
                      "TCP observation exceeded its permitted sampling interval.")
        count += 1
        if live:
            print(f"samples={count} tcp_live={live}")
            raise slots.ReleaseError("Inactive slot still has TCP connections.")
        if previous is None:
            first = now
        if now - first >= MIN_ZERO_SECONDS:
            break
        previous = now
        time.sleep(SAMPLE_INTERVAL)
    slots.require(route.topology() == tls and identity(slot) == old and identity(peer) == active,
                  "Staging topology or process identity changed.")
    require_clean_route(expected)
    route.wait(peer, token, direct=True)
    route.wait(peer, token)
    require_clean_route(expected)
    live, _ = count_connections(old[1], namespace)
    slots.require(identity(slot) == old and identity(peer) == active, "Slot identity changed.")
    require_clean_route(expected)
    slots.require(route.topology() == tls, "Staging topology changed.")
    require_clean_route(expected)
    print(f"samples={count + 1} tcp_live={live} zero_window_seconds={int(now - first)}")
    slots.require(live == 0, "Inactive slot still has TCP connections.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slot", required=True, choices=("blue", "green"))
    parser.add_argument("--deployments-fenced", action="store_true")
    parser.add_argument("--all-route-references-checked", action="store_true")
    args = parser.parse_args()
    try:
        slots.require(os.geteuid() == 0, "Use a private root operator session.")
        slots.require(args.deployments_fenced and args.all_route_references_checked,
                      "Fence deployments and independently verify all staging route references.")
        token = os.environ.get("HOOKSTRIDE_PROBE_TOKEN")
        slots.require(token and not any(ch in token for ch in "\r\n"), "Synthetic token required.")
        with release_lock():
            observe(args.slot, token)
    except slots.ReleaseError as exc:
        parser.exit(1, str(exc) + "\n")
    except Exception:
        parser.exit(1, "Staging TCP evidence unavailable; inspect private state.\n")


if __name__ == "__main__":
    main()
