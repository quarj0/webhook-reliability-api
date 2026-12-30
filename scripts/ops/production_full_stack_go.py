"""Go ingress and delivery worker lifecycle for the shared, journaled production rollout.

The installed controller must supply the existing route observation callback
and hold the same writer lease around mutations. This component does not
commission a fleet, change database authority, or authorize public routing.
"""
import copy
import gzip
import hashlib
import io
import ipaddress
import json
import pathlib
import posixpath
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import unicodedata
from functools import lru_cache
from urllib.parse import unquote, urlsplit

from production_candidate_admission import GO_IMAGES
from production_full_stack_docker import ingress_name, verify_ingress_peer, verify_peer
from production_full_stack_drain import GO_PROJECT, require_stopped_peer
from production_full_stack_transaction import INGRESS_ROLES

DB_BRIDGE = GO_PROJECT + "_go-db"
EGRESS_BRIDGE = GO_PROJECT + "_go-egress"
COMMANDS = {"go-api": ["serve-production-ingress"], "go-destination-probe": ["serve-probes"]}
CHECKS = {"go-api": "check-health", "go-destination-probe": "check-probe-health"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _direct_tls_database_uri(value):
    """Canonicalize only a direct, explicitly verified PostgreSQL URI.

    Credentials remain in process memory, never in guard error messages.
    Reject ambiguous libpq routing, startup options and TLS aliases rather
    than treating them as equivalent. Percent escapes are decoded once.
    """
    require(type(value) is str and 0 < len(value) <= 8192
            and value.startswith(("postgresql://", "postgres://"))
            and all(33 <= ord(ch) <= 126 for ch in value)
            and "#" not in value and "\\" not in value
            and not re.search(r"%(?![0-9A-Fa-f]{2})", value),
            "Invalid direct TLS database URI")

    def decode(raw):
        result = unquote(raw, encoding="utf-8", errors="strict")
        require(bool(result) and not any(unicodedata.category(ch).startswith("C")
                                         for ch in result), "Invalid direct TLS database URI")
        return result

    uri = urlsplit(value)
    require(uri.scheme in ("postgres", "postgresql") and uri.netloc.count("@") == 1,
            "Invalid direct TLS database URI")
    userinfo, authority = uri.netloc.split("@")
    user_raw, separator, password_raw = userinfo.partition(":")
    require(separator and user_raw and password_raw, "Invalid direct TLS database URI")
    user, password = decode(user_raw), decode(password_raw)
    require(re.fullmatch(r"[A-Za-z0-9_.-]{1,63}", user)
            and uri.path.startswith("/") and uri.path.count("/") == 1,
            "Invalid direct TLS database URI")
    database = decode(uri.path[1:])
    require(re.fullmatch(r"[A-Za-z0-9_.-]{1,63}", database),
            "Invalid direct TLS database URI")

    if authority.startswith("["):
        match = re.fullmatch(r"\[([0-9A-Fa-f:.]+)\](?::([0-9]{1,5}))?", authority)
        require(match, "Invalid direct TLS database URI")
        host = str(ipaddress.IPv6Address(match[1]))
    else:
        match = re.fullmatch(r"([A-Za-z0-9.-]{1,253})(?::([0-9]{1,5}))?", authority)
        require(match, "Invalid direct TLS database URI")
        host = match[1].lower()
        require(all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                    for label in host.split(".")), "Invalid direct TLS database URI")
        if re.fullmatch(r"[0-9.]+", host):
            host = str(ipaddress.IPv4Address(host))
    port = int(match[2]) if match[2] is not None else 5432
    require(0 < port <= 65535 and (match[2] is None or str(port) == match[2]),
            "Invalid direct TLS database URI")

    query = {}
    for pair in uri.query.split("&"):
        require(pair.count("=") == 1, "Invalid direct TLS database URI")
        key_raw, val_raw = pair.split("=")
        key, val = decode(key_raw), decode(val_raw)
        require(key not in query, "Invalid direct TLS database URI")
        query[key] = val
    require(query == {"sslmode": "verify-full", "sslrootcert": "/run/hookstride-db/ca.crt"},
            "Invalid direct TLS database URI")
    return (uri.scheme, user, password, host, port, database,
            query["sslmode"], query["sslrootcert"])


def _direct_tls_defaults_safe(env):
    # An omitted URI port inherits PGPORT in libpq; do not silently equate
    # that with the gateway's explicit default. Other ambient routing,
    # startup role, or client TLS transport overrides cannot certify a
    # direct source binding either. URI credentials are explicit.
    env = {} if env is None else env
    return env.get("PGPORT", "") in ("", "5432") and not any(env.get(key) for key in (
        "PGSERVICE", "PGSERVICEFILE", "PGSYSCONFDIR", "PGOPTIONS", "PGHOSTADDR",
        "PGTARGETSESSIONATTRS", "PGLOADBALANCEHOSTS", "PGSSLCERT", "PGSSLKEY",
        "PGSSLCRL", "PGSSLCRLDIR", "PGSSLNEGOTIATION", "PGGSSENCMODE", "PGREQUIREPEER",
    ))


def same_direct_tls_database(left, right, *, left_env=None, right_env=None):
    """Equal effective scope and credentials, allowing only URI representation."""
    try:
        return (_direct_tls_defaults_safe(left_env) and _direct_tls_defaults_safe(right_env)
                and _direct_tls_database_uri(left) == _direct_tls_database_uri(right))
    except (ValueError, UnicodeError, TypeError):
        return False


def private_bridge(engine, name):
    network = engine.network(name)
    require(network["Name"] == name and network["Driver"] == "bridge"
            and network["Internal"] is True and network.get("EnableIPv6") is False,
            "Go ingress requires an isolated IPv4 bridge")
    return network


def ingress_profile(engine, role, obj, revision):
    """Check live or staged ingress without dumping environment or secrets."""
    require(role in COMMANDS and re.fullmatch(r"[a-f0-9]{40}", revision),
            "Unexpected Go ingress role or revision")
    labels = obj["Config"]["Labels"]
    config = obj["Config"]
    hc = obj["HostConfig"]
    require(re.fullmatch(r"[a-f0-9]{64}", obj["Id"])
            and obj["Name"] == "/" + ingress_name(role, revision)
            and labels.get("org.opencontainers.image.revision") == revision
            and labels.get("com.docker.compose.project") == GO_PROJECT
            and labels.get("com.docker.compose.service") == role
            and labels.get("traefik.enable", "false") == "false"
            and config["Cmd"] == COMMANDS[role]
            and config["Entrypoint"] == ["/hookstride-data-plane"]
            and config["User"] == "65532:65532"
            and hc["Privileged"] is False and hc["ReadonlyRootfs"] is True
            and hc.get("PortBindings") in (None, {})
            and not hc.get("CapAdd") and "ALL" in (hc.get("CapDrop") or [])
            and any(value in ("no-new-privileges", "no-new-privileges:true")
                    for value in (hc.get("SecurityOpt") or []))
            and not hc.get("PidMode") and hc.get("IpcMode") != "host"
            and not hc.get("Links") and not hc.get("VolumesFrom"),
            "Go ingress security profile changed")
    endpoints = obj["NetworkSettings"]["Networks"]
    edge = DB_BRIDGE if role == "go-api" else EGRESS_BRIDGE
    remaining = set(endpoints) - {edge}
    require(edge in endpoints and len(remaining) == 1
            and hc["NetworkMode"] in endpoints, "Unexpected Go ingress network")
    shared = remaining.pop()
    require(shared not in (DB_BRIDGE, EGRESS_BRIDGE),
            "Private ingress bridge overlaps delivery or database network")
    for name, endpoint in endpoints.items():
        private_bridge(engine, name)
        require(not endpoint.get("IPAMConfig") and not endpoint.get("Links")
                and not endpoint.get("DriverOpts")
                and set(endpoint.get("Aliases") or []) == {ingress_name(role, revision)},
                "Go ingress must use dynamic, generation-specific network aliases")
    if role == "go-destination-probe":
        values = {}
        for entry in config["Env"]:
            key, sep, value = entry.partition("=")
            require(sep and key not in values, "Invalid Go probe environment")
            values[key] = value
        require(values.get("HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY")
                == "http://hookstride-production-go-egress:3128",
                "Go destination probe filtering proxy changed")
    if role == "go-api":
        mounts = obj["Mounts"]
        require(len(mounts) == 1 and mounts[0]["Type"] == "bind"
                and mounts[0]["Destination"] == "/run/hookstride-db/ca.crt"
                and mounts[0]["RW"] is False, "Go ingress database CA mount changed")
    else:
        require(not obj["Mounts"], "Destination probe must not mount host data")
    return shared


class GoIngressLifecycle:
    """Exact-ID lifecycle and private readiness checks for generation pairs."""

    def __init__(self, engine, docker, observe):
        require(engine.project == GO_PROJECT, "Go ingress requires the production Go project")
        self.engine, self.docker, self.observe = engine, docker, observe

    def _pair(self, plan, role):
        require(role in INGRESS_ROLES, "Unknown ingress role")
        revision = plan["revision"]
        digest = plan["images"]["go"]
        require(re.fullmatch(GO_IMAGES["go"], digest), "Invalid Go image receipt")
        image = self.engine.image(digest)
        require(digest in image["RepoDigests"]
                and image["Config"]["Labels"]["org.opencontainers.image.revision"] == revision,
                "Go image identity differs from verified receipt")
        old, new = (self.engine.inspect(plan[side][role]) for side in ("old", "new"))
        require(old["Id"] == plan["old"][role] and new["Id"] == plan["new"][role],
                "Ingress container identity changed")
        shared = ingress_profile(self.engine, role, old, plan["old_revision"])
        require(ingress_profile(self.engine, role, new, revision) == shared,
                "Candidate ingress bridge changed")
        verify_ingress_peer(old, new, image["Id"], revision, role)
        require(
            all(item["Id"] in {old["Id"], new["Id"]} for item in self.engine.containers(role)),
            "Unexpected third ingress generation",
        )
        return old, new, image["Id"], shared

    def _healthy(self, obj, role):
        if not obj["State"]["Running"] or obj["State"].get("Restarting"):
            return False
        identity = obj["Id"]
        if not self.engine.term_ready(identity):
            return False
        self.docker(["exec", identity, "/hookstride-data-plane", "check-worker-network"], 10)
        self.docker(["exec", identity, "/hookstride-data-plane", CHECKS[role]], 10)
        return True

    def _verify(self, plan, side):
        bridges = set()
        for role in INGRESS_ROLES:
            old, new, _, shared = self._pair(plan, role)
            bridges.add(shared)
            obj = old if side == "old" else new
            if not self._healthy(obj, role):
                return False
        return len(bridges) == 1

    def verify_previous_ingress(self, plan):
        return self._verify(plan, "old")

    def verify_candidate_ingress(self, plan):
        return self._verify(plan, "new")

    def start_candidate_ingress(self, plan):
        require(self.verify_previous_ingress(plan) is True, "Serving ingress not ready")
        for role in INGRESS_ROLES:
            old, new, image_id, _ = self._pair(plan, role)
            self.engine.start_ingress_peer(
                role, new["Id"], old["Id"], image_id, plan["revision"],
            )
            deadline = time.monotonic() + 60
            while True:
                _, current, _, _ = self._pair(plan, role)
                try:
                    if self._healthy(current, role):
                        break
                except (OSError, RuntimeError):
                    pass
                require(time.monotonic() < deadline, "Candidate Go ingress readiness timed out")
                time.sleep(2)
            self.engine.set_restart_policy(new["Id"], "unless-stopped")
        require(self.verify_candidate_ingress(plan) is True, "Candidate ingress not ready")

    def _retire(self, plan, inactive_side, active_side):
        slot = plan["old_slot"] if active_side == "old" else plan["new_slot"]
        for role in reversed(INGRESS_ROLES):
            require(self.observe(slot) is True and self._verify(plan, active_side) is True,
                    "Cannot retire ingress without verified serving route")
            old, new, _, _ = self._pair(plan, role)
            obj = old if inactive_side == "old" else new
            self.engine.stop(role, obj["Id"])
            require_stopped_peer(self.engine, role, obj["Id"])

    def discard_candidate_ingress(self, plan):
        self._retire(plan, "new", "old")

    def retire_previous_ingress(self, plan):
        self._retire(plan, "old", "new")

    def verify_ingress_retired(self, plan):
        for role in INGRESS_ROLES:
            old, _, _, _ = self._pair(plan, role)
            require_stopped_peer(self.engine, role, old["Id"])
        return True


WORKER = "go-worker"
WORKER_FLAGS = {
    "HOOKSTRIDE_GO_REQUIRE_DELIVERY_AUTHORITY": "1",
    "HOOKSTRIDE_GO_DELIVERY_AUTHORITY_EPOCH": "1",
    "HOOKSTRIDE_GO_REQUIRE_ISOLATED_WORKER": "1",
    "HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY": "http://hookstride-production-go-egress:3128",
}


def worker_profile(engine, obj, revision):
    """Refuse a worker outside the commissioned, isolated delivery profile."""
    config, hc = obj["Config"], obj["HostConfig"]
    labels = config["Labels"]
    require(re.fullmatch(r"[a-f0-9]{64}", obj["Id"])
            and labels.get("org.opencontainers.image.revision") == revision
            and labels.get("com.docker.compose.project") == GO_PROJECT
            and labels.get("com.docker.compose.service") == WORKER
            and labels.get("traefik.enable", "false") == "false"
            and config["Cmd"] == ["deliver-production-fleet"]
            and config["Entrypoint"] == ["/hookstride-data-plane"]
            and config["User"] == "65532:65532"
            and config.get("Healthcheck", {}).get("Test") ==
            ["CMD", "/hookstride-data-plane", "check-fleet-worker"]
            and hc["Privileged"] is False and hc["ReadonlyRootfs"] is True
            and not hc.get("PortBindings") and not hc.get("CapAdd")
            and "ALL" in (hc.get("CapDrop") or [])
            and any(value in ("no-new-privileges", "no-new-privileges:true")
                    for value in (hc.get("SecurityOpt") or []))
            and not hc.get("PidMode") and hc.get("IpcMode") != "host"
            and not hc.get("Links") and not hc.get("VolumesFrom"),
            "Go worker security profile changed")
    endpoints = obj["NetworkSettings"]["Networks"]
    require(set(endpoints) == {DB_BRIDGE, EGRESS_BRIDGE}
            and hc["NetworkMode"] in endpoints, "Unexpected Go worker network")
    for name, endpoint in endpoints.items():
        private_bridge(engine, name)
        require(not endpoint.get("IPAMConfig") and not endpoint.get("Links")
                and not endpoint.get("DriverOpts"), "Unexpected Go worker endpoint")
    mounts = obj["Mounts"]
    require(len(mounts) == 1 and mounts[0]["Type"] == "bind"
            and mounts[0]["Destination"] == "/run/hookstride-db/ca.crt"
            and mounts[0]["RW"] is False, "Go worker database CA mount changed")
    env = {}
    for entry in config["Env"]:
        key, sep, value = entry.partition("=")
        require(sep and key not in env, "Invalid Go worker environment")
        env[key] = value
    require(all(env.get(key) == value for key, value in WORKER_FLAGS.items())
            and re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}",
                             env.get("HOOKSTRIDE_GO_FLEET_TARGET_ID", ""))
            and env["HOOKSTRIDE_GO_FLEET_TARGET_ID"] != "00000000-0000-0000-0000-000000000000"
            and not any(env.get(key) for key in (
                "HOOKSTRIDE_GO_DELIVERY_PROJECT_ID", "HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS",
                "HOOKSTRIDE_GO_INBOUND_CONFIG_FILE")),
            "Go worker fleet binding changed")


class GoWorkerLifecycle:
    """Singleton adapter for the existing runtime journal, not a commissioning CLI."""

    def __init__(self, engine, docker):
        require(engine.project == GO_PROJECT, "Go worker requires the production Go project")
        self.engine, self.docker = engine, docker

    def _pair(self, plan):
        revision, digest = plan["revision"], plan["images"]["go"]
        require(re.fullmatch(GO_IMAGES["go"], digest), "Invalid Go image receipt")
        image = self.engine.image(digest)
        require(digest in image["RepoDigests"]
                and image["Config"]["Labels"]["org.opencontainers.image.revision"] == revision,
                "Go worker image differs from verified receipt")
        old, new = (self.engine.inspect(plan[side][WORKER]) for side in ("old", "new"))
        require(old["Id"] == plan["old"][WORKER] and new["Id"] == plan["new"][WORKER]
                and new["Name"] == "/hookstride-prod-managed-go-worker-" + revision[:7],
                "Go worker identity changed")
        worker_profile(self.engine, old, plan["old_revision"])
        worker_profile(self.engine, new, revision)
        verify_peer(old, new, image["Id"], revision)
        running = self.engine.containers(WORKER)
        require(len(running) <= 1 and all(item["Id"] in {old["Id"], new["Id"]} for item in running),
                "Unexpected concurrent Go worker")
        return old, new

    def _healthy(self, identity):
        obj = self.engine.inspect(identity)
        if (not obj["State"]["Running"] or obj["State"].get("Restarting")
                or [item["Id"] for item in self.engine.containers(WORKER)] != [identity]
                or not self.engine.term_ready(identity)):
            return False
        self.docker(["exec", identity, "/hookstride-data-plane", "check-worker-network"], 10)
        self.docker(["exec", identity, "/hookstride-data-plane", "check-fleet-worker"], 10)
        return True

    def verify_worker(self, plan, side):
        require(side in ("old", "new"), "Invalid Go worker generation")
        old, new = self._pair(plan)
        active, inactive = (old, new) if side == "old" else (new, old)
        require_stopped_peer(self.engine, WORKER, inactive["Id"])
        return self._healthy(active["Id"])

    def ensure_stopped(self, plan, identity):
        old, new = self._pair(plan)
        require(identity in (old["Id"], new["Id"]), "Unknown Go worker identity")
        self.engine.stop(WORKER, identity)
        require_stopped_peer(self.engine, WORKER, identity)

    def ensure_running(self, plan, identity, peer):
        old, new = self._pair(plan)
        require((identity, peer) in ((old["Id"], new["Id"]), (new["Id"], old["Id"])),
                "Unknown Go worker generation")
        require_stopped_peer(self.engine, WORKER, peer)
        self.engine.start(WORKER, identity, peer)
        deadline = time.monotonic() + 75
        while True:
            self._pair(plan)
            require_stopped_peer(self.engine, WORKER, peer)
            try:
                if self._healthy(identity):
                    break
            except (OSError, RuntimeError, subprocess.SubprocessError):
                pass
            require(time.monotonic() < deadline, "Go worker readiness timed out")
            time.sleep(2)
        self.engine.set_restart_policy(identity, "unless-stopped")
        require(self.verify_worker(plan, "new" if identity == new["Id"] else "old") is True,
                "Go worker readiness changed")


GATEWAY_SIGNATURE = (
    "import hashlib,psycopg; from pathlib import Path; "
    "p=Path('deploy/egress/database_gateway.py'); "
    "print(hashlib.sha256(p.read_bytes()).hexdigest(),psycopg.__version__,psycopg.pq.version())"
)
PROXY_UPLINK = GO_PROJECT + "_proxy-uplink"
RETAINED = {"go-database-gateway": "database-gateway", "go-egress-proxy": "egress-proxy"}


def image_runtime(image):
    """Ignore release metadata, never filesystem or execution configuration."""
    config = copy.deepcopy(image["Config"])
    config.pop("Labels", None)
    return image["RootFS"], config, image["Os"], image["Architecture"]


# Exact reviewed HTTPS CONNECT-only egress source after production sed.
# The known default Ubuntu Squid snakeoil certificate is not used by this
# configuration; no TLS interception or proxy TLS trust changes are allowed.
PROXY_CONFIG_SHA = "3c7bb12e256226c991b39642a1c1070de986d11fbc2dfab42746b185ebba5f9a"
PROXY_CONFIG_PATH = "etc/squid/squid.conf"
PROXY_LAYER_LIMIT = 2 * 1024 * 1024
PROXY_ARCHIVE_LIMIT = 1024 * 1024 * 1024
PROXY_ALLOWED_PATHS = {".", "etc", "etc/squid", PROXY_CONFIG_PATH}
SNAKEOIL_CERT = "/etc/ssl/certs/ssl-cert-snakeoil.pem"
SNAKEOIL_KEY = "/etc/ssl/private/ssl-cert-snakeoil.key"


def _proxy_layer_semantics(raw, diff_id):
    """Read a bounded authenticated config layer, never extract files."""
    require(len(raw) <= PROXY_LAYER_LIMIT, "Proxy config layer is too large")
    if raw.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            raw = stream.read(PROXY_LAYER_LIMIT + 1)
    require(len(raw) <= PROXY_LAYER_LIMIT
            and "sha256:" + hashlib.sha256(raw).hexdigest() == diff_id,
            "Proxy config layer digest changed")
    result = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for member in archive:
            require(not member.name.startswith("/")
                    and ".." not in pathlib.PurePosixPath(member.name).parts,
                    "Unsafe proxy layer path")
            name = posixpath.normpath(member.name)
            require(name in PROXY_ALLOWED_PATHS and name not in result
                    and not member.issparse() and not member.linkname,
                    "Unexpected proxy config layer member")
            if name == PROXY_CONFIG_PATH:
                require(member.isfile() and 0 < member.size <= 65536,
                        "Unexpected proxy configuration file")
                content_sha = hashlib.sha256(archive.extractfile(member).read()).hexdigest()
            else:
                require(member.isdir() and member.size == 0, "Unexpected proxy config directory")
                content_sha = None
            result[name] = (
                member.type, member.mode, member.uid, member.gid, member.uname,
                member.gname, member.size, member.linkname, member.devmajor, member.devminor,
                tuple(sorted((k, v) for k, v in member.pax_headers.items()
                             if k not in ("mtime", "atime", "ctime"))), content_sha,
            )
    require(PROXY_CONFIG_PATH in result, "Proxy config layer omitted configuration")
    return result


def _proxy_archive_semantics(path, old_layers, new_layers):
    require(path.stat().st_size <= PROXY_ARCHIVE_LIMIT, "Proxy archive too large")
    changed = [
        i for i, (old, new) in enumerate(zip(old_layers, new_layers, strict=False)) if old != new
    ]
    require(len(old_layers) == len(new_layers) and len(old_layers) >= 3 and changed
            and set(changed) <= set(range(len(old_layers) - 2, len(old_layers))),
            "Proxy base image changed; separate infrastructure rollout required")
    with tarfile.open(path, mode="r:") as archive:
        members = {}
        for member in archive:
            name = posixpath.normpath(member.name)
            require(not member.name.startswith("/")
                    and ".." not in pathlib.PurePosixPath(member.name).parts
                    and name not in members and len(members) < 256,
                    "Invalid proxy image archive")
            members[name] = member

        def read(name, maximum):
            require(type(name) is str and not name.startswith("/")
                    and ".." not in pathlib.PurePosixPath(name).parts,
                    "Invalid proxy archive member path")
            member = members[posixpath.normpath(name)]
            require(member.isfile() and member.size <= maximum, "Invalid proxy archive member")
            return archive.extractfile(member).read()

        manifest = json.loads(read("manifest.json", 65536))
        require(type(manifest) is list and 0 < len(manifest) <= 4,
                "Invalid proxy archive manifest")
        matched = {}
        for entry in manifest:
            config = json.loads(read(entry["Config"], 262144))
            layers = tuple(config["rootfs"]["diff_ids"])
            if layers in (old_layers, new_layers):
                require(layers not in matched and len(entry["Layers"]) == len(layers),
                        "Ambiguous proxy image manifest")
                matched[layers] = entry["Layers"]
        require(set(matched) == {old_layers, new_layers}, "Proxy image rootfs not bound")
        final_sha = None
        for index in changed:
            left = _proxy_layer_semantics(read(matched[old_layers][index], PROXY_LAYER_LIMIT),
                                          old_layers[index])
            right = _proxy_layer_semantics(read(matched[new_layers][index], PROXY_LAYER_LIMIT),
                                           new_layers[index])
            require(left == right, "Proxy config layer content or metadata changed")
            final_sha = right[PROXY_CONFIG_PATH][-1]
        # If only the penultimate layer differs, the final identical layer
        # remains authoritative. Validate its actual final bytes as well.
        if changed[-1] != len(new_layers) - 1:
            final = _proxy_layer_semantics(read(matched[new_layers][-1], PROXY_LAYER_LIMIT),
                                           new_layers[-1])
            final_sha = final[PROXY_CONFIG_PATH][-1]
        require(final_sha == PROXY_CONFIG_SHA, "Proxy configuration review required")
        return final_sha


@lru_cache(maxsize=4)
def _retained_proxy_layer_proof(old_id, new_id, old_layers, new_layers, size):
    """Only cache exact successful immutable-image pair proof in this process."""
    require(all(re.fullmatch(r"sha256:[0-9a-f]{64}", image) for image in (old_id, new_id))
            and type(size) is int and 0 < size <= PROXY_ARCHIVE_LIMIT - 67108864,
            "Invalid proxy image size or identity")
    with tempfile.TemporaryDirectory(prefix="hookstride-egress-proof-") as directory:
        require(shutil.disk_usage(directory).free >= size + 67108864,
                "Insufficient private scratch space for proxy image proof")
        path = pathlib.Path(directory) / "images.tar"
        try:
            subprocess.run(
                ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock", "image", "save",
                 "-o", str(path), old_id, new_id],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=120, check=True,
            )
            return _proxy_archive_semantics(path, old_layers, new_layers)
        except (OSError, ValueError, KeyError, TypeError, tarfile.TarError,
                subprocess.SubprocessError):
            raise ValueError("Retained proxy semantic image proof refused") from None


def retained_proxy_compatible(current, candidate):
    """Strict runtime equality, or only two verified timestamp-only layers."""
    if image_runtime(current) == image_runtime(candidate):
        return True
    current_fs, current_config, current_os, current_arch = image_runtime(current)
    new_fs, new_config, new_os, new_arch = image_runtime(candidate)
    old_layers, new_layers = tuple(current_fs["Layers"]), tuple(new_fs["Layers"])
    changed = [
        i for i, (old, new) in enumerate(zip(old_layers, new_layers, strict=False)) if old != new
    ]
    require(current_config == new_config and current_os == new_os and current_arch == new_arch
            and {k: v for k, v in current_fs.items() if k != "Layers"}
            == {k: v for k, v in new_fs.items() if k != "Layers"}
            and len(old_layers) == len(new_layers) and len(old_layers) >= 3 and changed
            and set(changed) <= set(range(len(old_layers) - 2, len(old_layers)))
            and old_layers[:-2] == new_layers[:-2]
            and any(re.fullmatch(GO_IMAGES["go_egress"], digest)
                    for digest in current.get("RepoDigests", [])),
            "Proxy runtime changed; separate infrastructure rollout required")
    require(_retained_proxy_layer_proof(
        current["Id"], candidate["Id"], old_layers, new_layers,
        current["Size"] + candidate["Size"],
    ) == PROXY_CONFIG_SHA, "Proxy runtime changed; separate infrastructure rollout required")
    return True


def default_snakeoil_drift(changes):
    """Exactly base-generated cert/key/alias plus parent directory metadata."""
    protected = [line for line in changes
                 if re.match(r"[ACD] /(?:etc|usr|bin|sbin|lib|opt)(?:/|$)", line)]
    if not protected:
        return None
    aliases = [line[2:] for line in protected
               if re.fullmatch(r"A /etc/ssl/certs/[0-9a-f]{8}\.0", line)]
    expected = {
        "C /etc", "C /etc/ssl", "C /etc/ssl/certs", "C /etc/ssl/private",
        "A " + SNAKEOIL_CERT, "A " + SNAKEOIL_KEY,
    }
    require(len(aliases) == 1 and len(protected) == 7
            and set(protected) == expected | {"A " + aliases[0]},
            "Retained proxy executable or configuration changed")
    return aliases[0]


# No private key bytes are read. Only the expected base entrypoint behavior,
# live exact CONNECT-only config, certificate, symlink and filesystem metadata
# are checked. The base generated alias is not used for TLS interception.
SNAKEOIL_PROOF = r"""
entry="$1"; alias="$2"
case "$entry" in /*) ;; *) entry="$(command -v "$entry")";; esac
test -f "$entry" && test ! -L "$entry"
set -- $(stat -c '%a %u' "$entry")
test "$2" = 0
case "$1" in 755|555|700|500) ;; *) exit 1;; esac
grep -Eq '^[[:space:]]*(/usr/sbin/)?make-ssl-cert[[:space:]]+'\
'generate-default-snakeoil([[:space:]]|$)' "$entry"
cert=/etc/ssl/certs/ssl-cert-snakeoil.pem
key=/etc/ssl/private/ssl-cert-snakeoil.key
test -f "$cert" && test ! -L "$cert" && test -f "$key" && test ! -L "$key"
test -L "$alias" && test "$(readlink -f "$alias")" = "$cert"
set -- $(stat -c '%u %h' "$alias")
test "$1" = 0 && test "$2" = 1
test "$(basename "$alias")" = "$(openssl x509 -in "$cert" -noout -subject_hash).0"
subject="$(openssl x509 -in "$cert" -noout -subject -nameopt RFC2253)"
issuer="$(openssl x509 -in "$cert" -noout -issuer -nameopt RFC2253)"
test "${subject#subject=}" = "${issuer#issuer=}"
openssl verify -check_ss_sig -CAfile "$cert" "$cert" >/dev/null
set -- $(stat -c '%a %u %g %h' "$cert")
test "$1" = 644 && test "$2" = 0 && test "$3" = 0 && test "$4" = 1
gid="$(getent group ssl-cert | cut -d: -f3)"
test -n "$gid"
set -- $(stat -c '%a %u %g %h' "$key")
test "$2" = 0 && test "$4" = 1
if test "$1" = 640; then test "$3" = "$gid"; else test "$1" = 600; fi
for dir in /etc /etc/ssl /etc/ssl/certs; do
 test -d "$dir" && test ! -L "$dir"
 set -- $(stat -c '%a %u %g' "$dir")
 test "$2" = 0 && test "$3" = 0
 case "$1" in 755|555) ;; *) exit 1;; esac
done
test -d /etc/ssl/private && test ! -L /etc/ssl/private
set -- $(stat -c '%a %u %g' /etc/ssl/private)
test "$2" = 0
case "$1" in 700) ;; 710|750) test "$3" = "$gid";; *) exit 1;; esac
"""


def prove_proxy_snakeoil(docker, identity, image, alias):
    entrypoint = image["Config"].get("Entrypoint")
    require(type(entrypoint) is list and len(entrypoint) in (1, 2, 3),
            "Unexpected proxy entrypoint for generated certificate")
    entry = entrypoint[-1]
    require(type(entry) is str
            and re.fullmatch(r"(?:/[A-Za-z0-9_.-]+)*/?[A-Za-z0-9_.-]+\.sh", entry)
            and ".." not in pathlib.PurePosixPath(entry).parts
            and entrypoint[:-1] in ([], ["/bin/sh"], ["/bin/bash"], ["bash"], ["sh"],
                                    ["/usr/bin/tini", "--"], ["/sbin/tini", "--"]),
            "Unexpected proxy entrypoint for generated certificate")
    live = docker(["exec", identity, "sha256sum", "/" + PROXY_CONFIG_PATH], 15).split()
    require(live == [PROXY_CONFIG_SHA.encode(), ("/" + PROXY_CONFIG_PATH).encode()],
            "Proxy CONNECT-only configuration changed")
    docker(["exec", identity, "sh", "-ceu", SNAKEOIL_PROOF, "sh", entry, alias], 20)


class GoRetainedInfrastructure:
    """Read-only checks of fixed-address dependencies under the writer lease."""

    def __init__(self, engine, docker, database_network):
        require(engine.project == GO_PROJECT, "Unexpected retained fleet project")
        require(database_network not in {DB_BRIDGE, EGRESS_BRIDGE, PROXY_UPLINK},
                "Unexpected upstream database network")
        self.engine, self.docker = engine, docker
        self.database_network = database_network

    def _service(self, plan, role):
        identity = plan["retained"][role]
        service = RETAINED[role]
        require(re.fullmatch(r"[a-f0-9]{64}", identity), "Invalid retained identity")
        ids = self.docker([
            "ps", "-q", "--no-trunc", "--filter",
            "label=com.docker.compose.project=" + GO_PROJECT,
            "--filter", "label=com.docker.compose.service=" + service,
        ], 10).decode().splitlines()
        obj = self.engine.inspect(identity)
        labels, hc = obj["Config"]["Labels"], obj["HostConfig"]
        require(ids == [identity] and obj["Id"] == identity
                and labels.get("com.docker.compose.project") == GO_PROJECT
                and labels.get("com.docker.compose.service") == service
                and labels.get("traefik.enable", "false") == "false"
                and obj["State"]["Running"] is True and not obj["State"].get("Restarting")
                and obj["State"].get("Health", {}).get("Status") == "healthy"
                and hc["RestartPolicy"]["Name"] == "unless-stopped"
                and hc["Privileged"] is False and not hc.get("PortBindings")
                and not hc.get("PidMode") and hc.get("IpcMode") != "host"
                and not hc.get("Links") and not hc.get("VolumesFrom"),
                "Retained infrastructure identity or health changed")
        return obj

    def _gateway(self, plan):
        obj = self._service(plan, "go-database-gateway")
        endpoints = obj["NetworkSettings"]["Networks"]
        config = obj["Config"]
        require(set(endpoints) == {DB_BRIDGE, self.database_network}
                and obj["HostConfig"]["NetworkMode"] in endpoints
                and endpoints[DB_BRIDGE]["IPAddress"] == "10.240.246.4"
                and (endpoints[DB_BRIDGE].get("IPAMConfig") or {}).get("IPv4Address")
                == "10.240.246.4"
                and config["Cmd"] == ["python", "deploy/egress/database_gateway.py"],
                "Retained database gateway topology changed")
        private_bridge(self.engine, DB_BRIDGE)
        private_bridge(self.engine, self.database_network)
        api = self.engine.inspect(plan["new_slot"])
        env = dict(entry.split("=", 1) for entry in config["Env"])
        api_env = dict(entry.split("=", 1) for entry in api["Config"]["Env"])
        require(same_direct_tls_database(env.get("DATABASE_URL"), api_env.get("DATABASE_URL"),
                                         left_env=env, right_env=api_env)
                and env.get("DATABASE_GATEWAY_BIND_HOST") == "10.240.246.4",
                "Retained gateway database binding changed")
        mounts = obj["Mounts"]
        api_mounts = api["Mounts"]
        require(len(mounts) == len(api_mounts) == 1
                and mounts[0]["Type"] == "bind"
                and mounts[0]["Destination"] == "/run/hookstride-db/ca.crt"
                and mounts[0]["RW"] is False
                and mounts[0]["Source"] == api_mounts[0]["Source"],
                "Retained gateway CA differs")
        identity = obj["Id"]
        require(self.docker(["exec", identity, "python", "-B", "-c", GATEWAY_SIGNATURE], 15)
                == self.docker(["exec", plan["new_slot"], "python", "-B", "-c",
                                GATEWAY_SIGNATURE], 15),
                "Gateway implementation changed; separate infrastructure rollout required")
        self.docker(["exec", identity, "python", "deploy/egress/database_gateway.py", "--check"],
                    20)

    def _proxy(self, plan):
        obj = self._service(plan, "go-egress-proxy")
        endpoints = obj["NetworkSettings"]["Networks"]
        require(set(endpoints) == {EGRESS_BRIDGE, PROXY_UPLINK}
                and obj["HostConfig"]["NetworkMode"] in endpoints
                and "hookstride-production-go-egress" in
                (endpoints[EGRESS_BRIDGE].get("Aliases") or []),
                "Retained filtering proxy topology changed")
        private_bridge(self.engine, EGRESS_BRIDGE)
        uplink = self.engine.network(PROXY_UPLINK)
        require(uplink["Name"] == PROXY_UPLINK and uplink["Driver"] == "bridge"
                and uplink["Internal"] is False, "Unexpected proxy uplink")
        digest = plan["images"]["go_egress"]
        require(re.fullmatch(GO_IMAGES["go_egress"], digest), "Invalid proxy receipt")
        candidate = self.engine.image(digest)
        current = self.engine.image(obj["Image"])
        require(digest in candidate["RepoDigests"]
                and candidate["Config"]["Labels"]["org.opencontainers.image.revision"]
                == plan["revision"] and current["Id"] == obj["Image"],
                "Proxy runtime changed; separate infrastructure rollout required")
        require(retained_proxy_compatible(current, candidate),
                "Proxy runtime changed; separate infrastructure rollout required")
        # No bind or volume may replace executable or configuration paths.
        require(all(m["Destination"] in ("/var/log/squid", "/var/spool/squid")
                    for m in obj["Mounts"]), "Unexpected retained proxy mount")
        identity = obj["Id"]
        changes = self.docker(["diff", identity], 15).decode().splitlines()
        alias = default_snakeoil_drift(changes)
        if alias is not None:
            prove_proxy_snakeoil(self.docker, identity, current, alias)
        elif image_runtime(current) != image_runtime(candidate):
            live = self.docker(["exec", identity, "sha256sum", "/" + PROXY_CONFIG_PATH], 15)
            require(live.split() == [PROXY_CONFIG_SHA.encode(), ("/" + PROXY_CONFIG_PATH).encode()],
                    "Proxy CONNECT-only configuration changed")
        self.docker(["exec", identity, "squid", "-k", "check"], 15)

    def verify_retained(self, plan):
        self._gateway(plan)
        self._proxy(plan)
        return True
