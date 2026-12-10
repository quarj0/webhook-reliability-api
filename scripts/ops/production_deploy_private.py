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


def _profile(container):
    cfg, runner = container["Config"], container["HostConfig"]
    if (
        cfg.get("Cmd") != COMMAND or cfg.get("Entrypoint") not in (None, [])
        or cfg.get("WorkingDir") != "/app" or runner.get("Privileged") is not False
        or runner.get("PortBindings") not in (None, {})
        or runner.get("NetworkMode") != "coolify"
        or cfg.get("Labels", {}).get("traefik.enable") != "false"
        or set(container["NetworkSettings"]["Networks"]) != NETWORKS
    ):
        raise ValueError("Private API profile differs from the reviewed production shape")
    return _env(cfg["Env"]), _source_mount(container)


def _ready(slot, seconds=40):
    program = """
import json
import urllib.request as u
from urllib.error import HTTPError
base = "http://127.0.0.1:8000"
headers = {"Host": "api.hookstride.com", "X-Forwarded-Proto": "https"}
with u.urlopen(u.Request(base + "/ready/", headers=headers), timeout=5) as response:
    state = json.loads(response.read(4096))
    checks = state.get("checks", {})
    assert response.status == 200 and state.get("status") == "ready"
    assert checks.get("database") is True and checks.get("cache") is True
try:
    u.urlopen(u.Request(base + "/api/v1/events/", headers=headers), timeout=5)
except HTTPError as exc:
    assert exc.code == 401
else:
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
    _docker(["pull", image], 180)
    pinned = _inspect("image", image)
    cfg = pinned["Config"]
    if (
        image not in pinned.get("RepoDigests", [])
        or cfg.get("Labels", {}).get("org.opencontainers.image.revision") != revision
        or cfg.get("Entrypoint") not in (None, [])
        or cfg.get("User") != container["Config"].get("User")
        or cfg.get("WorkingDir") != "/app"
    ):
        raise ValueError("Published image does not match the production contract")

    # Docker CLI reads the inherited, anonymous file; no credentials enter
    # command arguments, the filesystem namespace, logs or the controller journal.
    with tempfile.TemporaryFile(mode="w+b") as envfile:
        envfile.write("".join(f"{name}={value}\n" for name, value in values.items()).encode())
        envfile.seek(0)
        fd = envfile.fileno()
        _docker([
            "create", "--name", slot, "--restart", "unless-stopped", "--network", "coolify",
            "--label", "traefik.enable=false", "--env-file", f"/proc/self/fd/{fd}",
            "--mount", f"type=bind,source={ca},target={DB_CA},readonly", image, *COMMAND,
        ], fds=(fd,))
    for network in sorted(NETWORKS - {"coolify"}):
        _docker(["network", "connect", network, slot])
    prepared = _inspect("container", slot)
    prepared_values, prepared_ca = _profile(prepared)
    if (
        prepared["Image"] != pinned["Id"] or not prepared["Id"]
        or prepared_values != values or prepared_ca != ca
        or prepared["HostConfig"].get("RestartPolicy", {}).get("Name") != "unless-stopped"
    ):
        raise RuntimeError("Prepared candidate does not faithfully match the active API")
    _docker(["start", prepared["Id"]])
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
