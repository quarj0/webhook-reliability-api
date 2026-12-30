#!/usr/bin/env python3
"""Staging-only real API slot rehearsal. Never change the public route or stop the stack."""
import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT = "axsrfycxktwbug2rufla5wyh"
HOST = "api-dev.hookstride.com"
PORTS = (18080, 18081, 18082)
STATE = Path("/var/lib/hookstride/staging-api-release")
INFRA = "263c625f320079f153a92c9330e9df3c54143039"
MARKER = "hookstride.staging-api-rehearsal"
NETWORKS = {PROJECT, PROJECT + "_default", "hookstride-staging-go-history"}
IMAGE = re.compile(r"ghcr\.io/quarj0/hookstride-staging-django@sha256:[0-9a-f]{64}")
REVISION = re.compile(r"[0-9a-f]{40}")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
COMMAND = [
    "gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000",
    "--workers", "3", "--timeout", "30", "--access-logfile", "-", "--error-logfile", "-",
]


class ReleaseError(RuntimeError):
    pass


def require(condition, reason):
    if not condition:
        raise ReleaseError(reason)


def command(args, *, timeout=60):
    # Do not echo raw Docker/git output on error: inspect contains credentials.
    result = subprocess.run(args, capture_output=True, timeout=timeout, check=False)
    require(result.returncode == 0, "Command failed; inspect locally without sharing secrets.")
    return result.stdout


def docker(*args, timeout=60):
    return command(["docker", "--host", "unix:///var/run/docker.sock", *args], timeout=timeout)


def inspect(kind, identifier):
    data = json.loads(docker("inspect", "--type", kind, identifier))
    require(len(data) == 1, "Expected one inspected object.")
    return data[0]


def source_config(source, *, require_healthy=True):
    config = source["Config"]
    labels = config.get("Labels") or {}
    require(labels.get("com.docker.compose.project") == PROJECT, "Not Django staging.")
    require(labels.get("com.docker.compose.service") == "api", "Not the staging API.")
    if require_healthy:
        require(source["State"].get("Running"), "Source API not running.")
        require(source["State"].get("Health", {}).get("Status") == "healthy",
                "Source API must be healthy.")
    require(config.get("Cmd") == COMMAND and not config.get("Entrypoint"),
            "Unexpected API command/entrypoint; inspect topology first.")
    require(not source.get("Mounts"), "Unexpected API mounts; inspect topology first.")
    host_config = source["HostConfig"]
    require(not host_config.get("Privileged") and not host_config.get("PortBindings"),
            "Unexpected privileged or published source API.")
    networks = set(source["NetworkSettings"]["Networks"])
    require(PROJECT + "_default" in networks and networks <= NETWORKS,
            "Unexpected API networks; inspect topology first.")
    return sorted(networks)


def environment(entries):
    values = {}
    for entry in entries:
        key, sep, value = entry.partition("=")
        require(sep and NAME.fullmatch(key) and key not in values
                and not any(c in value for c in "\r\n\x00"),
                "Invalid environment; cannot copy safely.")
        values[key] = value
    return values


def runtime_environment(source, image):
    current = environment(source["Config"]["Env"])
    defaults = environment(image["Config"].get("Env") or [])
    require(HOST in {host.strip() for host in current.get("DJANGO_ALLOWED_HOSTS", "").split(",")},
            "Staging host not configured.")
    require(current.get("DJANGO_DEBUG") == "0" and current.get("DATABASE_URL")
            and current.get("DJANGO_SECRET_KEY"), "Incomplete staging configuration.")
    return {
        key: value for key, value in current.items()
        if defaults.get(key) != value and key != "HOSTNAME" and not key.startswith("COOLIFY_")
    }


def live_source(*, require_healthy=True):
    args = ["ps"] if require_healthy else ["ps", "-a"]
    ids = docker(*args, "--filter", f"label=com.docker.compose.project={PROJECT}",
                 "--filter", "label=com.docker.compose.service=api", "-q").decode().split()
    sources = []
    for ident in ids:
        candidate = inspect("container", ident)
        labels = candidate["Config"].get("Labels") or {}
        slot = labels.get(MARKER)
        # A private slot may inherit the original Coolify Compose labels.
        if slot in {"blue", "green"} and labels.get("traefik.enable") == "false":
            name = candidate.get("Name", "").lstrip("/")
            expected = slot_name(slot)
            if name == expected:
                continue
            # An operator can retain an old slot by stopping it and appending
            # the exact mktemp suffix. Never ignore an active or public match.
            archived = re.fullmatch(re.escape(expected) + r"-before-[A-Za-z0-9]{6}", name)
            binding = {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(slot_port(slot))}]}
            if (archived and candidate.get("State", {}).get("Running") is False
                    and candidate.get("HostConfig", {}).get("PortBindings") == binding):
                continue
        sources.append(candidate)
    require(len(sources) == 1, "Expected one Django staging API.")
    source = sources[0]
    source_config(source, require_healthy=require_healthy)
    return source


def slot_name(slot):
    require(slot in {"blue", "green"}, "Invalid slot.")
    return f"hookstride-staging-api-rehearsal-{slot}"


def slot_port(slot):
    return PORTS[1 if slot == "blue" else 2]


def slot_args(slot, image, networks, envfile):
    return [
        "create", "--pull=never", "--name", slot_name(slot), "--label", MARKER + "=" + slot,
        "--label", "traefik.enable=false", "--security-opt", "no-new-privileges:true",
        "--network", networks[0], "--publish", f"127.0.0.1:{slot_port(slot)}:8000",
        "--env-file", str(envfile), image, *COMMAND,
    ]


def prepare(slot, image, revision, baseline):
    source = live_source()
    networks = source_config(source)
    if baseline:
        require(slot == "blue" and image is None and revision is None,
                "Baseline uses the live staging API image in blue only.")
        image = source["Image"]
    else:
        require(image and IMAGE.fullmatch(image) and revision and REVISION.fullmatch(revision),
                "Supply the reviewed staging Django registry digest and commit SHA.")
    candidate = inspect("image", image)
    if not baseline:
        labels = candidate["Config"].get("Labels") or {}
        require(labels.get("org.opencontainers.image.revision") == revision,
                "Image does not match the verified candidate revision.")
    require(candidate["Config"].get("User") in {"appuser", "10001", "10001:10001"},
            "Candidate must run unprivileged.")
    require(not candidate["Config"].get("Entrypoint"), "Unexpected candidate entrypoint.")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", candidate["Id"]), "Invalid image ID.")
    values = runtime_environment(source, inspect("image", source["Image"]))
    # Keep secrets out of argv, logs and persistent files. The temporary file is private.
    with tempfile.NamedTemporaryFile(mode="w", dir=STATE) as envfile:
        for key, value in sorted(values.items()):
            envfile.write(f"{key}={value}\n")
        envfile.flush()
        docker(*slot_args(slot, candidate["Id"], networks, envfile.name))
    for network in networks[1:]:
        docker("network", "connect", network, slot_name(slot))
    docker("start", slot_name(slot))
    check_slot(slot)
    print(f"{slot}: started, migration check passed. Not publicly routed.")


def check_slot(slot):
    data = inspect("container", slot_name(slot))
    require(data["Config"]["Labels"].get(MARKER) == slot, "Unexpected slot ownership.")
    require(data["State"]["Running"] and data["Config"]["Cmd"] == COMMAND,
            "Slot is not running the expected API.")
    require(data["HostConfig"].get("PortBindings") ==
            {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(slot_port(slot))}]},
            "Unexpected slot exposure.")
    require(set(data["NetworkSettings"]["Networks"]) <= NETWORKS,
            "Unexpected slot networks.")
    # No DDL is performed. Any unapplied migration blocks the rehearsal.
    docker("exec", slot_name(slot), "python", "manage.py", "migrate", "--check",
           "--noinput", timeout=90)


def control(action, slot, checkout):
    require(bool(os.environ.get("HOOKSTRIDE_PROBE_TOKEN")), "Set a synthetic probe token.")
    if action in {"init", "switch"}:
        check_slot(slot)
        if action == "switch":
            check_slot("green" if slot == "blue" else "blue")
    # Use the exact already-reviewed infrastructure controller, not a mutable checkout file.
    program = command(["git", "-C", checkout, "show", f"{INFRA}:deploy/api_cutover.py"])
    with tempfile.NamedTemporaryFile(suffix=".py", dir=STATE) as temp:
        temp.write(program)
        temp.flush()
        command([sys.executable, temp.name, action, "--directory", str(STATE / "proxy"),
                 "--ports", *map(str, PORTS), "--host", HOST, "--slot", slot], timeout=100)
    print(f"{action}: reviewed controller completed; both slots retained.")


def inventory():
    source = live_source()
    proxy = inspect("container", "coolify-proxy")
    route_rules = {
        key: value for key, value in (source["Config"].get("Labels") or {}).items()
        if key.startswith("traefik.http.routers.") and key.endswith(".rule")
    }
    print(json.dumps({
        "api": source["Name"].lstrip("/"),
        "api_networks": source_config(source),
        "api_route_rules": route_rules,
        "proxy_networks": sorted(proxy["NetworkSettings"]["Networks"]),
        "proxy_network_mode": proxy["HostConfig"]["NetworkMode"],
        "candidate_ports": PORTS,
    }, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("inventory", "prepare", "init", "switch", "recover", "stop")
    )
    parser.add_argument("--slot", choices=("blue", "green"), default="blue")
    parser.add_argument("--image")
    parser.add_argument("--revision")
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--infra-checkout")
    parser.add_argument("--deployments-fenced", action="store_true")
    args = parser.parse_args()
    try:
        require(os.geteuid() == 0, "Run in a private root operator session.")
        if args.action == "inventory":
            inventory()
            return
        require(args.deployments_fenced,
                "Suspend Coolify auto and CI staging deployments before rehearsing.")
        STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(not STATE.is_symlink() and STATE.stat().st_uid == 0
                and not STATE.stat().st_mode & 0o077, "Private root state required.")
        with (STATE / "release.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            require(not (STATE / "traefik.pending.json").exists(),
                    "Recover the public route transaction before slot operations.")
            if args.action in {"prepare", "stop"}:
                require(not Path("/data/coolify/proxy/dynamic/"
                                 "hookstride-staging-api-cutover.yaml").exists(),
                        "Detach the managed public route before slot preparation or stop.")
            if args.action == "prepare":
                require(not (STATE / "proxy/cutover.pending.json").exists(),
                        "Recover pending cutover before preparing another slot.")
                prepare(args.slot, args.image, args.revision, args.baseline)
            else:
                require(args.infra_checkout, "Provide the reviewed infrastructure checkout.")
                control(args.action, args.slot, args.infra_checkout)
    except (ReleaseError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        # Only expose our fixed messages, never raw command/driver exception data.
        parser.exit(1, (str(exc) if isinstance(exc, ReleaseError)
                        else "Staging rehearsal failed; inspect privately.") + "\n")


if __name__ == "__main__":
    main()
