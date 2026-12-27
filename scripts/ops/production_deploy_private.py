"""Prepare an isolated Django candidate without touching managed routing."""

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit
from uuid import UUID

from discover_production_candidate import SHA
from production_candidate_admission import IMAGE
from production_deploy_shadow import HOST_HOME, NETWORKS, _active_revision
from production_forward_manifest import _private_bytes, _unique, canonical, manifest_digest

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


def _profile(container, *, preparing=False, private_network=None):
    cfg, runner = container["Config"], container["HostConfig"]
    networks = set(container["NetworkSettings"]["Networks"])
    allowed = NETWORKS if private_network is None else NETWORKS | {private_network}
    expected_networks = {"coolify"} <= networks <= allowed if preparing else networks == allowed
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


def _ready(slot, seconds=40, *, runtime=False):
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
    if runtime:
        program = program.replace("/api/v1/events/", "/control/v2/me/")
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


OPS_READER_DSN = "HOOKSTRIDE_OPS_GO_FLEET_READ_DSN"
OPS_READER_TARGET = "HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID"
OPS_READER_ROLE = "hookstride_ops_fleet_reader"
OPS_READER_SQL_SHA256 = "75e0dc886cc1d578d4fe33514ee9d9f56192faf05f2a1c8e3b8f72acf16831ef"
OPS_READER_FUNCTION_SHA256 = "76787cc0cecce8be47ea5b4c441ed594da90ed93cc44d033f5cdf8827b9f1650"
OPS_READER_CHECKS = {
    "tls_verify_full_channel_binding", "exact_login_and_database", "exact_escrow_target",
    "function_only_effective_acl", "no_untrusted_members",
}
OPS_READER_PROBE = (
    "from apps.operator_dashboard.fleet_aggregate import read_go; "
    "raise SystemExit(0 if read_go(1, ())['coverage']=="
    "'active_commissioned_production_projects' else 1)"
)


def _ops_reader_endpoint(values, dsn, target):
    """Only the exact existing DB endpoint, distinct TLS reader and canonical target."""
    try:
        if (not isinstance(dsn, str) or not dsn.startswith(("postgresql://", "postgres://"))
                or not 0 < len(dsn) <= 4096 or re.search(r"%(?![0-9a-fA-F]{2})", dsn)
                or any(ord(c) <= 32 or ord(c) == 127 for c in dsn)):
            raise ValueError
        uri = urlsplit(dsn)
        source = urlsplit(values["DATABASE_URL"])
        query = parse_qsl(uri.query, keep_blank_values=True, strict_parsing=True, errors="strict")
        pin = UUID(target)
        username = unquote(uri.username or "", errors="strict")
        password = unquote(uri.password or "", errors="strict")
        if (
            not pin.int or str(pin) != target or not uri.hostname or "," in uri.hostname
            or not uri.path.startswith("/") or "/" in unquote(uri.path[1:], errors="strict")
            or not unquote(uri.path[1:], errors="strict") or uri.fragment or not uri.port
            or username != OPS_READER_ROLE or not password
            or any(ord(c) < 32 or ord(c) == 127 for c in password)
            or len(query) != 3 or len({key for key, _ in query}) != 3
            or dict(query) != {"sslmode": "verify-full", "sslrootcert": DB_CA,
                               "channel_binding": "require"}
            or uri.hostname != source.hostname or uri.port != (source.port or 5432)
            or unquote(uri.path[1:], errors="strict") != unquote(source.path[1:])
            or any(values.get(key) for key in (
                "PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS",
            ))
        ):
            raise ValueError
        existing_pin = values.get("HOOKSTRIDE_GO_FLEET_TARGET_ID")
        if existing_pin and existing_pin != target:
            raise ValueError
        return unquote(uri.path[1:], errors="strict")
    except (ValueError, TypeError, KeyError, UnicodeError, AttributeError):
        raise ValueError("Invalid exact Ops reader connection profile") from None


def _ops_reader_environment(values, old_revision, revision, *, background):
    """A root-approved initial API-only injection, never arbitrary env or rotation."""
    dsn, target = values.get(OPS_READER_DSN), values.get(OPS_READER_TARGET)
    if background:
        if dsn or target:
            raise ValueError("Ops reader must remain isolated from background runtimes")
        return values
    if dsn or target:
        if not dsn or not target:
            raise ValueError("Incomplete existing Ops reader profile")
        _ops_reader_endpoint(values, dsn, target)
        # Subsequent ordinary API generations retain the already commissioned
        # credential byte-for-byte. A manifest cannot replace it.
        return values
    if old_revision == revision:
        return values
    path = HOST_HOME / "reviewed-ops-reader.json"
    if not os.path.lexists(path):
        return values
    try:
        profile = json.loads(_private_bytes(path).decode(), object_pairs_hook=_unique)
        if type(profile) is not dict or set(profile) != {
            "schema_version", "old_revision", "candidate_revision", "dsn", "target_id",
            "proof_sha256",
        } or type(profile["schema_version"]) is not int or profile["schema_version"] != 1:
            raise ValueError
        if (not SHA.fullmatch(profile["old_revision"])
                or not SHA.fullmatch(profile["candidate_revision"])):
            raise ValueError
        if profile["old_revision"] != old_revision or profile["candidate_revision"] != revision:
            return values
        raw = _private_bytes(HOST_HOME / "reviewed-ops-reader-proof.json")
        if hashlib.sha256(raw).hexdigest() != profile["proof_sha256"]:
            raise ValueError
        proof = json.loads(raw.decode(), object_pairs_hook=_unique)
        db = _ops_reader_endpoint(values, profile["dsn"], profile["target_id"])
        if type(proof) is not dict or set(proof) != {
            "schema_version", "old_revision", "candidate_revision", "database", "target_id",
            "reader_role", "sql_sha256", "function_definition_sha256", "checks",
        } or type(proof["schema_version"]) is not int or proof["schema_version"] != 1:
            raise ValueError
        if (
            any(proof[key] != profile[key] for key in (
                "old_revision", "candidate_revision", "target_id",
            ))
            or proof["database"] != db or proof["reader_role"] != OPS_READER_ROLE
            or proof["sql_sha256"] != OPS_READER_SQL_SHA256
            or proof["function_definition_sha256"] != OPS_READER_FUNCTION_SHA256
            or type(proof["checks"]) is not dict or set(proof["checks"]) != OPS_READER_CHECKS
            or any(value is not True for value in proof["checks"].values())
        ):
            raise ValueError
        return {**values, OPS_READER_DSN: profile["dsn"], OPS_READER_TARGET: profile["target_id"]}
    except (OSError, ValueError, TypeError, UnicodeError, KeyError):
        raise ValueError("Untrusted reviewed Ops reader authority") from None


def generation_environment(values, old_revision, revision, *, background=False):
    """Change only the exact commissioned private Go origins."""
    if not SHA.fullmatch(old_revision) or not SHA.fullmatch(revision):
        raise ValueError("Exact Go generation required")
    result = dict(values)
    for key in PUBLIC_GO_ORIGINS:
        value = result.get(key, "")
        permitted = {PUBLIC_API, PUBLIC_API + "/"}
        if key == "HOOKSTRIDE_GO_INBOUND_ORIGIN":
            permitted |= {"", PUBLIC_API + "/go", PUBLIC_API + "/go/"}
        if background and not value:
            continue
        if value not in permitted:
            raise ValueError("Public Go origin must remain on the production HTTPS edge")
    for key, role in GO_ORIGINS.items():
        if background and not result.get(key):
            continue
        old = f"http://hookstride-prod-managed-{role}-{old_revision[:7]}:8088"
        if result.get(key) != old:
            raise ValueError("Go origin does not match commissioned generation")
        result[key] = f"http://hookstride-prod-managed-{role}-{revision[:7]}:8088"
    return _ops_reader_environment(result, old_revision, revision, background=background)


def _runtime_kwargs(private_network):
    return {"private_network": private_network} if private_network is not None else {}


def _runtime_network(private_network):
    if private_network is None:
        return
    from production_full_stack_docker import DockerEngine
    from production_full_stack_drain import GO_PROJECT
    from production_full_stack_go import DB_BRIDGE, EGRESS_BRIDGE, PROXY_UPLINK, private_bridge

    if private_network in NETWORKS | {DB_BRIDGE, EGRESS_BRIDGE, PROXY_UPLINK}:
        raise ValueError("Go private network overlaps another production network")
    private_bridge(DockerEngine(GO_PROJECT), private_network)


def stage_private(active, candidate, slot, *, before_ready=None, private_network=None):
    """Prepare a pinned image. Never bind ports or create a worker."""

    _runtime_network(private_network)
    network_args = _runtime_kwargs(private_network)
    revision, image = candidate["revision"], candidate["image"]
    match = NAME.fullmatch(slot)
    if (
        not SHA.fullmatch(revision) or not re.fullmatch(IMAGE, image)
        or not match or match[1] != revision[:7] or slot == active["slot"]
        or _active_revision(active["slot"], **network_args) != active["revision"]
    ):
        raise ValueError("Unexpected production staging identity")
    container = _inspect("container", active["slot"])
    values, ca = _profile(container, **network_args)
    if private_network is not None:
        values = generation_environment(values, active["revision"], revision)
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
    prepared_values, prepared_ca = _profile(prepared, preparing=True, **network_args)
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
    allowed = NETWORKS if private_network is None else NETWORKS | {private_network}
    for network in sorted(allowed - set(prepared["NetworkSettings"]["Networks"])):
        _docker(["network", "connect", network, prepared["Id"]])
    if prepared["State"]["Running"] is not True:
        _docker(["start", prepared["Id"]])
    if _active_revision(slot, **network_args) != revision:
        raise RuntimeError("Started candidate did not match the verified revision")
    if before_ready is not None:
        before_ready()
    if private_network is None:
        _ready(slot)
    else:
        _ready(slot, runtime=True)
        if values.get(OPS_READER_DSN):
            # Actual private pre-staging proof. Keep optional reporting
            # availability out of terminal public-route recovery.
            _docker(["exec", slot, "python", "manage.py", "shell", "-c", OPS_READER_PROBE], 12)


def compatible(active, candidate, slot, *, private_network=None):
    """Fail closed on any pending schema work; never run a migration."""
    network_args = _runtime_kwargs(private_network)
    if (
        _active_revision(active["slot"], **network_args) != active["revision"]
        or _active_revision(slot, **network_args) != candidate["revision"]
    ):
        return False
    if private_network is not None:
        old_env, old_ca = _profile(_inspect("container", active["slot"]), **network_args)
        new_env, new_ca = _profile(_inspect("container", slot), **network_args)
        if (old_ca != new_ca or generation_environment(
            old_env, active["revision"], candidate["revision"],
        ) != new_env):
            return False
    for name in (active["slot"], slot):
        if private_network is None:
            _ready(name)
        else:
            _ready(name, runtime=True)
        _docker(["exec", name, "python", "manage.py", "migrate",
                 "--check", "--noinput", "--verbosity", "0"], 30)
    return True


# Compatibility bridge for the exact owner-approved initial Testing schema
# release whose candidate binds the existing read-only backup default in the
# plan fingerprint. The protected manifest digest covers revisions, scope,
# proof, and all ordered source entries. No other report gets this extension.
REVIEWED_TESTING_BACKUP_MANIFEST = (
    "a531dfd013d98058478441ecbc81dc2e86230dd9db128fc45b49a52cab5e63eb"
)


def _expansion_report(data, database, *, applied, reviewed_manifest=None):
    report = json.loads(data)
    if (
        not isinstance(report, dict)
        or set(report) != {"database", "migrations", "plan_sha256", "applied"}
        or report["database"] != database or report["applied"] is not applied
        or not isinstance(report["migrations"], list)
    ):
        raise ValueError("Unexpected schema expansion report")
    for item in report["migrations"]:
        if (
            not isinstance(item, list) or len(item) != 2
            or not all(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_]+", value)
                       for value in item)
        ):
            raise ValueError("Unexpected migration identity")
    value = {"database": database, "migrations": report["migrations"]}
    if reviewed_manifest is not None:
        value["reviewed_manifest_sha256"] = manifest_digest(reviewed_manifest)
        if value["reviewed_manifest_sha256"] == REVIEWED_TESTING_BACKUP_MANIFEST:
            value["testing_backup_default"] = True
    payload = canonical(value)
    if report["plan_sha256"] != hashlib.sha256(payload.encode()).hexdigest():
        raise ValueError("Schema expansion plan fingerprint mismatch")
    return report


def expand_candidate_schema(active, candidate, slot, *, fresh, allowed_migrations,
                            private_network=None, reviewed_manifest=None):
    """Execute only a verified additive plan under the caller's writer lock."""
    network_args = _runtime_kwargs(private_network)
    ready_args = {"runtime": True} if private_network is not None else {}
    if _active_revision(active["slot"], **network_args) != active["revision"]:
        raise RuntimeError("Serving revision changed before expansion")
    if _active_revision(slot, **network_args) != candidate["revision"] or not fresh():
        raise RuntimeError("Candidate changed before expansion")
    _ready(active["slot"], **ready_args)
    _docker(["exec", active["slot"], "python", "manage.py", "migrate",
             "--check", "--noinput", "--verbosity", "0"], 30)
    program = (
        "import os; os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings'); "
        "import django; django.setup(); from django.db import connection; "
        "connection.ensure_connection(); "
        "assert connection.vendor=='postgresql' and connection.connection.pgconn.ssl_in_use; "
        "\nwith connection.cursor() as cursor:\n"
        "    cursor.execute('SELECT current_database()')\n"
        "    print(cursor.fetchone()[0])"
    )
    database = _docker(["exec", active["slot"], "python", "-c", program], 30).decode().strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,63}", database):
        raise ValueError("Unexpected production database identity")
    args = ["exec", slot, "python", "manage.py", "production_expand_schema",
            "--expected-database", database, "--no-color"]
    if reviewed_manifest is not None:
        if reviewed_manifest["database"] != database:
            raise ValueError("Reviewed migration database identity differs")
        args += ["--reviewed-forward-manifest", canonical(reviewed_manifest)]
    report = _expansion_report(
        _docker(args, 45), database, applied=False, reviewed_manifest=reviewed_manifest,
    )
    if not {tuple(item) for item in report["migrations"]} <= allowed_migrations:
        raise ValueError("Pending schema expansion includes unapproved migration files")
    if report["migrations"]:
        if not fresh() or _active_revision(slot, **network_args) != candidate["revision"]:
            raise RuntimeError("Candidate changed before schema write")
        applied = _expansion_report(
            _docker([*args, "--apply-plan", report["plan_sha256"]], 180),
            database, applied=True, reviewed_manifest=reviewed_manifest,
        )
        if applied["migrations"] != report["migrations"]:
            raise RuntimeError("Applied schema plan differs from inspected plan")
    if _expansion_report(
        _docker(args, 45), database, applied=False, reviewed_manifest=reviewed_manifest,
    )["migrations"]:
        raise RuntimeError("Pending migrations remain after schema expansion")
    _ready(active["slot"], **ready_args)
    _docker(["exec", active["slot"], "python", "manage.py", "migrate",
             "--check", "--noinput", "--verbosity", "0"], 30)
