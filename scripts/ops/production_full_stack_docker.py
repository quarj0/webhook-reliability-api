"""Exact Docker peer preparation and lifecycle primitives.

Production uses only the local Unix socket. A separate disposable rehearsal
may inject its own socket and project. Secrets stay in memory, never argv or
logs. No production entrypoint is provided by this module.
"""
import copy
import http.client
import json
import os
import re
import socket
import stat
import subprocess
import time
from pathlib import Path
from urllib.parse import quote, urlencode

from production_deploy_private import generation_environment
from production_full_stack_drain import (
    GO_PROJECT,
    graceful_stop,
    require_cleanly_stopped,
    require_stopped_peer,
    roles_for_project,
)

MAX_RESPONSE = 8 * 1024 * 1024
ID = re.compile(r"[0-9a-f]{64}")
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}")
MANAGED = "io.hookstride.full-stack-rollout"
ROLES = frozenset({"worker", "beat", "delivery-recovery"})
TERM_PROBE = (
    "from pathlib import Path; "
    "fields=dict(line.split(\":\",1) for line in "
    "Path(\"/proc/1/status\").read_text().splitlines() if \":\" in line); "
    "raise SystemExit(not (int(fields[\"SigCgt\"],16)&(1<<14)) "
    "or bool(int(fields[\"SigIgn\"],16)&(1<<14)))"
)



def require(condition, message):
    if not condition:
        raise ValueError(message)


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout=30):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def _restart(obj):
    return obj["HostConfig"]["RestartPolicy"]


def _host_config(obj):
    cfg = copy.deepcopy(obj["HostConfig"])
    cfg.pop("RestartPolicy", None)
    cfg["OomKillDisable"] = cfg.get("OomKillDisable") or False
    # Null/empty DNS are identical no-override representations. Explicit
    # resolver lists and every other host setting still compare exactly.
    if cfg.get("Dns") is None or cfg["Dns"] == []:
        cfg["Dns"] = []
    return cfg


def _environment(entries):
    pairs = [entry.partition("=") for entry in entries]
    require(all(sep and key and "\n" not in value and "\r" not in value
                for key, sep, value in pairs), "Invalid cloned environment")
    result = {key: value for key, _, value in pairs}
    require(len(result) == len(pairs), "Duplicate environment key")
    return result


def _config(obj):
    cfg = copy.deepcopy(obj["Config"])
    for key in ("Hostname", "Image", "Labels"):
        cfg.pop(key, None)
    cfg["Env"] = _environment(cfg["Env"])
    return cfg


def _labels(old, revision):
    labels = dict(old["Config"]["Labels"])
    labels.update({"traefik.enable": "false", MANAGED: "true",
                   "org.opencontainers.image.revision": revision,
                   "org.opencontainers.image.source":
                       "https://github.com/quarj0/webhook-reliability-api"})
    return labels


def _endpoints(obj):
    result = {}
    for name, endpoint in obj["NetworkSettings"]["Networks"].items():
        require(NAME.fullmatch(name), "Unexpected network name")
        require(not endpoint.get("Links") and not endpoint.get("DriverOpts"),
                "Unsupported endpoint configuration")
        # The allocated address is not an IPAM request. Keep only explicitly
        # requested IPs, aliases and gateway priority, not runtime endpoint IDs.
        cfg = {key: copy.deepcopy(endpoint[key])
               for key in ("IPAMConfig", "Aliases", "GwPriority")
               if endpoint.get(key) is not None}
        result[name] = cfg
    require(bool(result), "Missing configured networks")
    return result


def _mounts(obj):
    return sorted(
        (m["Type"], m["Source"], m["Destination"], m["RW"], m.get("Propagation"))
        for m in obj["Mounts"]
    )


def runtime_peer_environment(old, revision, *, previous_revision):
    labels = old["Config"]["Labels"]
    require(labels.get("com.docker.compose.service") in ROLES
            and labels.get("org.opencontainers.image.revision") == previous_revision,
            "Runtime environment updates require an exact Django background generation")
    return generation_environment(_environment(old["Config"]["Env"]),
                                  previous_revision, revision, background=True)


def clone_request(old, image, revision, *, previous_revision=None):
    """Return a private Engine create payload with restart disabled."""
    hc = copy.deepcopy(old["HostConfig"])
    require(
        hc.get("Privileged") is False and hc.get("PortBindings") in (None, {})
        and hc.get("NetworkMode") not in ("host", "none")
        and not hc.get("PidMode") and hc.get("IpcMode") != "host"
        and not any(hc.get(key) for key in ("VolumesFrom", "Links", "ContainerIDFile")),
        "Unsupported original runtime profile",
    )
    require(_restart(old)["Name"] in ("no", "unless-stopped"),
            "Unsupported original restart policy")
    hc["RestartPolicy"] = {"Name": "no", "MaximumRetryCount": 0}
    cfg = copy.deepcopy(old["Config"])
    cfg.pop("Hostname", None)
    cfg["Image"] = image
    cfg["Labels"] = _labels(old, revision)
    if previous_revision is not None:
        values = runtime_peer_environment(old, revision, previous_revision=previous_revision)
        cfg["Env"] = [f"{key}={value}" for key, value in values.items()]
    endpoints = _endpoints(old)
    require(hc["NetworkMode"] in endpoints, "Primary network is not a named endpoint")
    return {**cfg, "HostConfig": hc, "NetworkingConfig": {"EndpointsConfig": endpoints}}


def verify_peer(old, new, image_id, revision, *, previous_revision=None):
    """Require parity, excluding only identity and deliberate restart fencing."""
    expected = _config(old)
    if previous_revision is not None:
        expected["Env"] = runtime_peer_environment(
            old, revision, previous_revision=previous_revision,
        )
    require(
        old["Id"] != new["Id"] and new["Image"] == image_id
        and new["Config"]["Labels"] == _labels(old, revision)
        and expected == _config(new)
        and _host_config(old) == _host_config(new)
        and _mounts(old) == _mounts(new)
        and _endpoints(old) == _endpoints(new),
        "Prepared peer runtime differs from original",
    )


INGRESS_ROLES = frozenset({"go-api", "go-destination-probe"})


def ingress_name(role, revision):
    require(role in INGRESS_ROLES and re.fullmatch(r"[a-f0-9]{40}", revision),
            "Invalid ingress generation")
    return "hookstride-prod-managed-" + role + "-" + revision[:7]


def ingress_request(old, image, revision, role):
    """Clone ingress without sharing a stable DNS alias or requesting an old IP."""
    name = ingress_name(role, revision)
    require(old["Config"]["Labels"].get("com.docker.compose.project") == GO_PROJECT
            and old["Config"]["Labels"].get("com.docker.compose.service") == role,
            "Unexpected ingress source")
    payload = clone_request(old, image, revision)
    endpoints = payload["NetworkingConfig"]["EndpointsConfig"]
    for endpoint in endpoints.values():
        require(not endpoint.get("IPAMConfig"), "Ingress requires dynamic network addresses")
        endpoint.pop("IPAMConfig", None)
        # Docker's container name remains routable, but no old service alias
        # must resolve to this candidate before the explicit route switch.
        endpoint["Aliases"] = [name]
    return payload


def verify_ingress_peer(old, new, image_id, revision, role):
    expected = ingress_request(old, new["Config"]["Image"], revision, role)
    require(old["Id"] != new["Id"] and new["Image"] == image_id
            and new["Name"] == "/" + ingress_name(role, revision)
            and new["Config"]["Labels"] == expected["Labels"]
            and _config(old) == _config(new)
            and _host_config(old) == _host_config(new)
            and _mounts(old) == _mounts(new),
            "Candidate ingress profile drift")
    actual = _endpoints(new)
    intended = expected["NetworkingConfig"]["EndpointsConfig"]
    require(set(actual) == set(intended), "Candidate ingress network drift")
    for network, endpoint in actual.items():
        require(not endpoint.get("IPAMConfig")
                and set(endpoint.get("Aliases") or []) == set(intended[network]["Aliases"])
                and endpoint.get("GwPriority", 0) == intended[network].get("GwPriority", 0),
                "Candidate ingress alias or IP drift")


class DockerEngine:
    def __init__(self, project, *, socket_path="/var/run/docker.sock", signal_dir=None):
        require(NAME.fullmatch(project), "Invalid project identity")
        self.project = project
        self.socket_path = socket_path
        self.signal_dir = Path(signal_dir) if signal_dir is not None else None

    def request(self, method, path, payload=None, expected=(200,)):
        conn = UnixConnection(self.socket_path)
        try:
            body = json.dumps(payload).encode() if payload is not None else None
            conn.request(method, path, body=body,
                         headers={"Content-Type": "application/json"} if body else {})
            with conn.getresponse() as response:
                data = response.read(MAX_RESPONSE + 1)
                require(response.status in expected and len(data) <= MAX_RESPONSE,
                        "Docker Engine request refused")
                return json.loads(data) if data else None
        finally:
            conn.close()

    def inspect(self, identity):
        require(ID.fullmatch(identity) or NAME.fullmatch(identity), "Invalid container identity")
        return self.request("GET", "/containers/" + quote(identity, safe="") + "/json")

    def find_exact(self, identity):
        """Idempotent lookup by immutable full ID, never a reusable name."""
        require(ID.fullmatch(identity), "Exact container ID required")
        query = urlencode({"all": "1", "filters": json.dumps({"id": [identity]})})
        result = self.request("GET", "/containers/json?" + query)
        require(isinstance(result, list) and len(result) <= 1
                and all(obj["Id"] == identity for obj in result),
                "Ambiguous container lookup")
        return self.inspect(identity) if result else None

    def remove_stopped(self, identity):
        """Never force removal, remove volumes, or remove by a reusable name."""
        require(ID.fullmatch(identity), "Exact container ID required")
        obj = self.find_exact(identity)
        if obj is None:
            return
        require(obj["Id"] == identity and obj["State"].get("Restarting") is False
                and obj["State"].get("Dead") is False, "Unsafe removal identity or state")
        require_cleanly_stopped(obj)
        self.request("DELETE", "/containers/" + identity + "?force=false&v=false",
                     expected=(204,))

    def image(self, image):
        return self.request("GET", "/images/" + quote(image, safe="") + "/json")

    def network(self, name):
        require(NAME.fullmatch(name), "Invalid network identity")
        return self.request("GET", "/networks/" + quote(name, safe=""))

    def containers(self, role, *, running=True):
        require(role in roles_for_project(self.project), "Unknown service")
        filters = {"label": ["com.docker.compose.project=" + self.project,
                             "com.docker.compose.service=" + role]}
        query = urlencode({"all": "0" if running else "1", "filters": json.dumps(filters)})
        return self.request("GET", "/containers/json?" + query)

    def create_peer(self, role, old, image, image_id, revision, *, previous_revision=None):
        require(role in roles_for_project(self.project) and re.fullmatch(r"[0-9a-f]{40}", revision),
                "Invalid candidate identity")
        require(previous_revision is None or (self.project != GO_PROJECT and role in ROLES),
                "Generation origin updates are restricted to Django background services")
        name = "hookstride-prod-managed-" + role + "-" + revision[:7]
        matches = [item for item in self.containers(role, running=False)
                   if "/" + name in item["Names"]]
        require(len(matches) <= 1, "Ambiguous prepared peer")
        if matches:
            peer = self.inspect(matches[0]["Id"])
        else:
            payload = clone_request(old, image, revision, previous_revision=previous_revision)
            result = self.request("POST", "/containers/create?" + urlencode({"name": name}),
                                  payload, expected=(201,))
            peer = self.inspect(result["Id"])
        verify_peer(old, peer, image_id, revision, previous_revision=previous_revision)
        require(peer["State"]["Status"] == "created" and _restart(peer)["Name"] == "no",
                "Prepared peer must not have started")
        return peer["Id"]

    def create_ingress_peer(self, role, old, image, image_id, revision):
        require(self.project == GO_PROJECT, "Ingress staging requires the Go project")
        name = ingress_name(role, revision)
        matches = [item for item in self.containers(role, running=False)
                   if "/" + name in item["Names"]]
        require(len(matches) <= 1, "Ambiguous ingress candidate")
        if matches:
            peer = self.inspect(matches[0]["Id"])
        else:
            payload = ingress_request(old, image, revision, role)
            result = self.request("POST", "/containers/create?" + urlencode({"name": name}),
                                  payload, expected=(201,))
            peer = self.inspect(result["Id"])
        verify_ingress_peer(old, peer, image_id, revision, role)
        require(peer["State"]["Status"] == "created" and _restart(peer)["Name"] == "no",
                "Ingress candidate must be stopped and fenced")
        return peer["Id"]

    def start_ingress_peer(self, role, identity, previous, image_id, revision):
        """Stage a verified ingress peer without stopping the serving generation."""
        require(self.project == GO_PROJECT and role in INGRESS_ROLES
                and ID.fullmatch(identity) and ID.fullmatch(previous) and identity != previous,
                "Invalid ingress staging request")
        old, new = self.inspect(previous), self.inspect(identity)
        require(old["Id"] == previous and new["Id"] == identity
                and old["State"]["Running"] is True, "Serving ingress changed")
        verify_ingress_peer(old, new, image_id, revision, role)
        require(all(item["Id"] in {previous, identity} for item in self.containers(role)),
                "Unexpected third ingress generation")
        require(_restart(new)["Name"] == "no", "Candidate restart fence changed")
        if not new["State"]["Running"]:
            require_stopped_peer(self, role, identity)
            self.retire_term_intent(identity)
            self.request("POST", "/containers/" + identity + "/start", expected=(204,))
        else:
            require(self.signal_dir is not None
                    and not os.path.lexists(self.signal_dir / identity),
                    "Candidate has an unresolved shutdown intent")

    def set_restart_policy(self, identity, policy):
        require(ID.fullmatch(identity) and policy in ("no", "unless-stopped"),
                "Invalid restart policy request")
        self.request("POST", "/containers/" + identity + "/update",
                     {"RestartPolicy": {"Name": policy, "MaximumRetryCount": 0}})

    def signal_term(self, identity):
        # Persist the intent before TERM. If interrupted between the marker
        # and signal, recovery polls rather than sending a second signal.
        require(ID.fullmatch(identity) and self.signal_dir is not None,
                "Drain requires a durable signal directory")
        directory = self.signal_dir
        info = directory.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                and not info.st_mode & 0o077 and directory.resolve() == directory.absolute(),
                "Untrusted signal directory")
        marker = directory / identity
        try:
            fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            existing = marker.lstat()
            require(stat.S_ISREG(existing.st_mode) and existing.st_uid == os.geteuid()
                    and existing.st_nlink == 1 and not existing.st_mode & 0o077,
                    "Untrusted drain marker")
            return
        with os.fdopen(fd, "wb") as stream:
            stream.write(b"TERM\n")
            stream.flush()
            os.fsync(stream.fileno())
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        self.request("POST", "/containers/" + identity + "/kill?signal=SIGTERM",
                     expected=(204,))

    def start(self, role, identity, peer):
        require(ID.fullmatch(identity) and ID.fullmatch(peer) and identity != peer,
                "Invalid start identities")
        require_stopped_peer(self, role, peer)
        running = self.containers(role)
        require(all(item["Id"] == identity for item in running),
                "Another service consumer is running")
        obj = self.inspect(identity)
        require(obj["Id"] == identity and obj["Config"]["Labels"].get(
            "com.docker.compose.project") == self.project
            and obj["Config"]["Labels"].get("com.docker.compose.service") == role,
            "Service identity changed")
        if obj["State"]["Running"]:
            # A running process with an unresolved TERM intent must never be
            # adopted, even if an outside writer changed its restart policy.
            if self.signal_dir is not None:
                require(not os.path.lexists(self.signal_dir / identity),
                        "Previously signalled service still running")
            return
        require_stopped_peer(self, role, identity)
        # The exact previous process is proven cleanly exited and fenced.
        # Retire its TERM intent durably BEFORE issuing start. A crash before
        # start leaves a stopped peer; a crash after start leaves a new
        # generation with no stale marker and restart policy still disabled.
        self.retire_term_intent(identity)
        self.request("POST", "/containers/" + identity + "/start", expected=(204,))

    def retire_term_intent(self, identity):
        """Called only under the writer lease after a clean stopped-peer check."""
        require(ID.fullmatch(identity) and self.signal_dir is not None,
                "Start requires a durable signal directory")
        directory = self.signal_dir
        info = directory.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                and not info.st_mode & 0o077 and directory.resolve() == directory.absolute(),
                "Untrusted signal directory")
        marker = directory / identity
        try:
            info = marker.lstat()
        except FileNotFoundError:
            # A previous start attempt may have already retired the marker.
            pass
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                    and info.st_nlink == 1 and not info.st_mode & 0o077,
                    "Untrusted drain marker")
            marker.unlink()
        # Sync even if absent: a previous invocation may have crashed between
        # unlink and fsync. Never start until that deletion is durable.
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def term_ready(self, identity):
        require(ID.fullmatch(identity), "Invalid drain identity")
        command = ["python", "-B", "-c", TERM_PROBE]
        if self.project == GO_PROJECT:
            obj = self.inspect(identity)
            labels = obj["Config"]["Labels"]
            require(obj["Id"] == identity
                    and labels.get("com.docker.compose.project") == self.project
                    and labels.get("com.docker.compose.service") in roles_for_project(self.project),
                    "Unexpected Go drain identity")
            if labels["com.docker.compose.service"] != "database-gateway":
                command = ["/hookstride-data-plane", "check-signal-ready"]
        result = subprocess.run(
            ["docker", "--host", "unix://" + self.socket_path, "exec", identity, *command],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": os.environ.get("HOME", "/root")},
        )
        return result.returncode == 0

    def stop(self, role, identity):
        require(role in roles_for_project(self.project) and ID.fullmatch(identity),
                "Invalid drain target")
        obj = self.inspect(identity)
        marker = self.signal_dir / identity if self.signal_dir is not None else None
        if obj["State"]["Running"] and (marker is None or not marker.exists()):
            # PID 1 ignores an unhandled TERM. Do not fence or send a signal
            # until the application has installed its own graceful handler.
            deadline = time.monotonic() + 30
            while not self.term_ready(identity):
                if time.monotonic() >= deadline:
                    raise RuntimeError("Graceful shutdown handler unavailable: " + role)
                time.sleep(1)
        try:
            graceful_stop(self, role, identity)
        except (ValueError, RuntimeError, TimeoutError) as exc:
            raise type(exc)(role + ": " + str(exc)) from None
