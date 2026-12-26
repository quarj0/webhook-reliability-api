"""Prepare an isolated Django candidate without touching managed routing."""

import json
import re
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from discover_production_candidate import SHA
from production_candidate_admission import IMAGE
from production_deploy_shadow import NETWORKS, _active_revision

DOCKER = ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock"]
NAME = re.compile(r"hookstride-prod-private-candidate-([a-f0-9]{7})")
KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
DB_CA = "/run/hookstride-db/ca.crt"
MANAGED_LABEL = "io.hookstride.managed-rollout"
COMMAND = [
    "gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000",
    "--workers", "3", "--timeout", "30", "--access-logfile", "-", "--error-logfile", "-",
]


def _docker(args, limit=30, fds=()):
    try:
        result = subprocess.run(
            [*DOCKER, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=limit, check=False, pass_fds=fds, env={
                "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
                "HOME": "/root",
            },
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("Private runtime command timed out") from None
    if result.returncode:
        raise RuntimeError("Private runtime command failed")
    return result.stdout


def _inspect(kind, target):
    value = json.loads(_docker(["inspect", "--type", kind, target]))
    if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], dict):
        raise RuntimeError("Unexpected Docker identity")
    return value[0]


def _env(entries):
    result = {}
    if not isinstance(entries, list) or not 0 < len(entries) <= 400:
        raise ValueError("Unexpected runtime environment")
    for entry in entries:
        key, sep, value = entry.partition("=")
        if (
            not sep or not KEY.fullmatch(key) or key in result
            or "\n" in value or "\r" in value or "\x00" in value
            or len(value) > 32000
        ):
            raise ValueError("Cannot clone runtime environment exactly")
        result[key] = value
    return result


def _source_mount(container):
    mounts = container.get("Mounts")
    if not isinstance(mounts, list) or len(mounts) != 1:
        raise ValueError("Expected only a read-only database CA mount")
    mount = mounts[0]
    source = mount.get("Source")
    if (
        mount.get("Type") != "bind" or mount.get("Destination") != DB_CA
        or mount.get("RW") is not False or mount.get("Propagation") != "rprivate"
        or not isinstance(source, str) or not source.startswith("/data/")
        or not re.fullmatch(r"/data/[A-Za-z0-9_./-]+", source)
    ):
        raise ValueError("Unrecognized database CA mount")
    src = Path(source)
    if src.resolve() != src or not stat.S_ISREG(src.lstat().st_mode):
        raise ValueError("Unexpected database CA file")
    return source


def _profile(container, *, preparing=False):
    cfg, runner = container["Config"], container["HostConfig"]
    networks = set(container["NetworkSettings"]["Networks"])
    expected_networks = {"coolify"} <= networks <= NETWORKS if preparing else networks == NETWORKS
    if (
        cfg.get("Cmd") != COMMAND or cfg.get("Entrypoint") not in (None, [])
        or cfg.get("WorkingDir") != "/app" or runner.get("Privileged") is not False
        or runner.get("PortBindings") not in (None, {})
        or runner.get("NetworkMode") != "coolify"
        or cfg.get("Labels", {}).get("traefik.enable") != "false"
        or not expected_networks
    ):
        raise ValueError("Private API profile differs from the reviewed production shape")
    return _env(cfg["Env"]), _source_mount(container)


def _ready(slot, seconds=40):
    program = """
import json
from http.client import HTTPConnection
headers = {"Host": "api.hookstride.com", "X-Forwarded-Proto": "https"}

def get(path):
    connection = HTTPConnection("127.0.0.1", 8000, timeout=5)
    try:
        connection.request("GET", path, headers=headers)
        with connection.getresponse() as response:
            return response.status, response.read(4096)
    finally:
        connection.close()

status, body = get("/ready/")
state = json.loads(body)
checks = state.get("checks", {})
if not (status == 200 and state.get("status") == "ready"
        and checks.get("database") is True and checks.get("cache") is True
        and get("/api/v1/events/")[0] == 401):
    raise SystemExit(1)
"""
    deadline = time.monotonic() + seconds
    while True:
        try:
            _docker(["exec", slot, "python", "-c", program], 15)
            return
        except RuntimeError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)


def _runtime_flags(profile):
    flags = ["--read-only"] if profile.get("ReadonlyRootfs") else []
    for field, option in (("CapAdd", "cap-add"), ("CapDrop", "cap-drop"),
                          ("SecurityOpt", "security-opt")):
        flags.extend(f"--{option}={value}" for value in (profile.get(field) or []))
    for field, option in (
        ("Memory", "memory"), ("MemoryReservation", "memory-reservation"),
        ("MemorySwap", "memory-swap"), ("PidsLimit", "pids-limit"),
        ("CpuShares", "cpu-shares"), ("CpuPeriod", "cpu-period"), ("CpuQuota", "cpu-quota"),
        ("CpusetCpus", "cpuset-cpus"), ("CpusetMems", "cpuset-mems"), ("ShmSize", "shm-size"),
    ):
        if profile.get(field):
            flags.append(f"--{option}={profile[field]}")
    # Preserve explicit DNS resolvers and their order; omitted/empty means no override.
    flags.extend(f"--dns={value}" for value in (profile.get("Dns") or []))
    # Equality of the entire HostConfig is checked before the candidate runs.
    # Settings without a matching flag stop the release instead of drifting.
    return flags


def _host_settings(profile):
    # Docker can report the default OOM policy as null after starting a
    # container and false before starting it. Both keep OOM killing enabled.
    result = {**profile, "OomKillDisable": profile.get("OomKillDisable") or False}
    # Docker CLI and Engine serialize an absent DNS override as null or [].
    if result.get("Dns") is None or result["Dns"] == []:
        result["Dns"] = []
    return result


GO_ORIGINS = {
    "HOOKSTRIDE_GO_DASHBOARD_ORIGIN": "go-api",
    "HOOKSTRIDE_GO_DESTINATION_PROBE_ORIGIN": "go-destination-probe",
}


PUBLIC_GO_ORIGINS = ("HOOKSTRIDE_GO_EVENT_API_ORIGIN", "HOOKSTRIDE_GO_INBOUND_ORIGIN")
PUBLIC_API = "https://api.hookstride.com"


def stage_private(active, candidate, slot):
    """Prepare a pinned image. Never bind ports or create a worker."""

    revision, image = candidate["revision"], candidate["image"]
    match = NAME.fullmatch(slot)
    if (
        not SHA.fullmatch(revision) or not re.fullmatch(IMAGE, image)
        or not match or match[1] != revision[:7] or slot == active["slot"]
        or _active_revision(active["slot"]) != active["revision"]
    ):
        raise ValueError("Unexpected production staging identity")
    container = _inspect("container", active["slot"])
    values, ca = _profile(container)
    host_config = container["HostConfig"]
    _docker(["pull", image], 180)
    pinned = _inspect("image", image)
    cfg = pinned["Config"]
    if (
        image not in pinned.get("RepoDigests", [])
        or cfg.get("Labels", {}).get("org.opencontainers.image.revision") != revision
        or cfg.get("Entrypoint") not in (None, [])
        or (cfg.get("User") or "") != (container["Config"].get("User") or "")
        or cfg.get("WorkingDir") != "/app"
    ):
        raise ValueError("Published image does not match the production contract")

    existing = _docker(["ps", "-aq", "--no-trunc", "--filter", f"name=^/{slot}$"]).strip()
    if not existing:
        ca_bind = f"{ca}:{DB_CA}:ro"
        mount = (["--volume", ca_bind] if host_config.get("Binds") == [ca_bind] else
                 ["--mount", f"type=bind,source={ca},target={DB_CA},readonly"])
        # Docker reads an inherited anonymous file. The environment remains
        # private from command arguments and the controller journal.
        with tempfile.TemporaryFile(mode="w+b") as envfile:
            envfile.write("".join(f"{name}={value}\n" for name, value in values.items()).encode())
            envfile.seek(0)
            fd = envfile.fileno()
            _docker([
                "create", "--name", slot, "--restart", "unless-stopped", "--network", "coolify",
                "--label", "traefik.enable=false", "--label", f"{MANAGED_LABEL}=true",
                "--env-file", f"/proc/self/fd/{fd}",
                *_runtime_flags(host_config), *mount, image, *COMMAND,
            ], fds=(fd,))
    prepared = _inspect("container", slot)
    prepared_values, prepared_ca = _profile(prepared, preparing=True)
    # The candidate has its own name and image labels. The parsed environment
    # is compared separately so Docker's environment ordering is immaterial.
    metadata = {"Hostname", "Image", "Labels", "Env"}
    expected_config = {k: v for k, v in container["Config"].items() if k not in metadata}
    prepared_config = {k: v for k, v in prepared["Config"].items() if k not in metadata}
    if (
        prepared["Image"] != pinned["Id"] or not prepared["Id"]
        or prepared["Config"]["Labels"].get(MANAGED_LABEL) != "true"
        or _host_settings(prepared["HostConfig"]) != _host_settings(host_config)
        or prepared_config != expected_config
        or prepared_values != values or prepared_ca != ca
    ):
        raise RuntimeError("Prepared candidate does not faithfully match the active API")
    for network in sorted(NETWORKS - set(prepared["NetworkSettings"]["Networks"])):
        _docker(["network", "connect", network, prepared["Id"]])
    if prepared["State"]["Running"] is not True:
        _docker(["start", prepared["Id"]])
    if _active_revision(slot) != revision:
        raise RuntimeError("Started candidate did not match the verified revision")
    _ready(slot)


def compatible(active, candidate, slot):
    """Fail closed on any pending schema work; never run a migration."""
    if (
        _active_revision(active["slot"]) != active["revision"]
        or _active_revision(slot) != candidate["revision"]
    ):
        return False
    for name in (active["slot"], slot):
        _ready(name)
        _docker(["exec", name, "python", "manage.py", "migrate",
                 "--check", "--noinput", "--verbosity", "0"], 30)
    return True
