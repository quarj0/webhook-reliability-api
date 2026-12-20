"""Prepare/verify an isolated Braintree Compose package without changing Docker."""

import argparse
import ipaddress
import json
import os
import re
import socket
import stat
import struct
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

from assert_isolated_compose import ROOT, fixture_environment

SOCKET = "/run/docker.sock"
DOCKER = ["docker", "--config", "/nonexistent", "--host", "unix://" + SOCKET]
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
BASELINE = ipaddress.ip_network("10.240.245.0/29")
PRIVATE = tuple(
    ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
NAME = re.compile(r"hs-bt-[a-z0-9][a-z0-9-]{5,30}\Z")
OUTPUT = re.compile(r"/[a-zA-Z0-9_./-]+\Z")
FILES = ("Dockerfile", "squid.conf", "same-daemon.compose.yml")


def daemon_identity(pid):
    boot = UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip())
    process = (Path(f"/proc/{pid}") / "stat").read_text()
    # The parenthesized comm field can contain spaces and parentheses.
    fields = process.rsplit(")", 1)[-1].split()
    if len(fields) <= 19 or fields[0] in {"X", "Z"}:
        raise ValueError("Docker process identity unavailable")
    start = int(fields[19])  # starttime is proc(5) field 22; fields starts at field 3.
    if not boot.int or start <= 0:
        raise ValueError("Docker process identity is invalid")
    return boot, pid, start


def local_daemon():
    """Prove the Unix peer is local dockerd in this Linux network namespace."""
    mode = os.stat(SOCKET, follow_symlinks=False)
    if os.geteuid() != 0 or mode.st_uid != 0 or not stat.S_ISSOCK(mode.st_mode):
        raise ValueError("use the local root-owned Docker Unix socket from the host")
    main_pid = int(read_command(
        "systemctl", "show", "docker.service", "-p", "MainPID", "--value",
    ))
    if main_pid <= 1:
        raise ValueError("Docker service is not already running; do not socket-activate it")
    identity = daemon_identity(main_pid)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(3)
        sock.connect(SOCKET)
        creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        pid, uid, _ = struct.unpack("3i", creds)
        if uid != 0 or pid <= 0:
            raise ValueError("Docker endpoint owner is not local root")
        peer = Path(f"/proc/{pid}")
        if pid == 1 and (peer / "comm").read_text().strip() == "systemd":
            # Docker's standard systemd unit receives the already-open Unix
            # listener from PID 1. Prove the dockerd MainPID holds that same
            # socket rather than accepting a generic forwarded Unix socket.
            pid = main_pid
            peer = Path(f"/proc/{pid}")
            listeners = []
            for line in Path("/proc/net/unix").read_text().splitlines()[1:]:
                row = line.split()
                if (len(row) == 8 and row[7] in {SOCKET, "/var/run/docker.sock"}
                        and row[3] == "00010000"):
                    listeners.append(f"socket:[{row[6]}]")
            if len(listeners) != 1 or not any(
                fd.is_symlink() and os.readlink(fd) == listeners[0]
                for fd in (peer / "fd").iterdir()
            ):
                raise ValueError("local dockerd has no matching activated socket")
        if (pid != main_pid or (peer / "comm").read_text().strip() != "dockerd"
                or not os.path.samefile(peer / "ns/net", "/proc/self/ns/net")):
            raise ValueError("Docker peer is not the local host daemon in this network namespace")
    if daemon_identity(main_pid) != identity:
        raise ValueError("Docker daemon changed during socket verification")
    return identity



def read_command(*args, env=None):
    result = subprocess.run(
        args, cwd=ROOT, env=env or {"PATH": SYSTEM_PATH, "HOME": "/nonexistent"},
        text=True, capture_output=True, check=True, timeout=20,
    )
    return result.stdout


def docker(*args):
    return read_command(*DOCKER, *args)


def v4(value):
    net = ipaddress.ip_network(value)
    return net if net.version == 4 else None


def configured_ipv4_pools(raw):
    values = json.loads(raw)
    if not isinstance(values, list) or not values:
        raise ValueError("an explicitly configured Docker IPv4 address pool is required")
    pools = set()
    for spec in values:
        base = ipaddress.ip_network(spec["Base"])
        size = spec["Size"]
        if type(size) is not int or not base.prefixlen <= size <= base.max_prefixlen:
            raise ValueError("malformed daemon address pool")
        if base.version == 4:
            pools.add(base)
    if not pools:
        raise ValueError("daemon IPv4 address pool is unavailable")
    return pools


def inventory():
    identity = local_daemon()
    if docker("info", "--format", "{{.Swarm.LocalNodeState}}").strip() != "inactive":
        raise ValueError("only a local standalone daemon is supported")
    list_format = "{{.ID}} {{.Name}}"
    listed = docker("network", "ls", "--format", list_format)
    networks = [line.split() for line in listed.splitlines()]
    if not networks or any(
        len(record) != 2 or re.fullmatch(r"[a-f0-9]{12,64}", record[0]) is None
        for record in networks
    ):
        raise ValueError("incomplete Docker network listing")
    raw_pools = docker("info", "--format", "{{json .DefaultAddressPools}}")
    ips = configured_ipv4_pools(raw_pools)
    for id_, _ in networks:
        value = json.loads(docker("network", "inspect", "--format", "{{json .IPAM.Config}}", id_))
        if value is not None and (
            not isinstance(value, list) or any(not isinstance(config, dict) for config in value)
        ):
            raise ValueError("incomplete Docker IPAM inventory")
        for config in value or []:
            if config.get("Subnet") and (net := v4(config["Subnet"])) is not None:
                ips.add(net)
    routes = json.loads(read_command("ip", "-j", "-4", "route", "show", "table", "all"))
    interfaces = json.loads(read_command("ip", "-j", "-4", "address", "show"))
    if not routes or not interfaces:
        raise ValueError("incomplete local IPv4 inventory")
    for route in routes:
        destination = route.get("dst", "default")
        if destination not in {"default", "0.0.0.0/0"}:
            ips.add(ipaddress.ip_network(destination, strict=False))
    for interface in interfaces:
        for info in interface.get("addr_info", []):
            ips.add(ipaddress.ip_network(f'{info["local"]}/{info["prefixlen"]}', strict=False))
    names = {entry[1] for entry in networks}
    names.update(docker("volume", "ls", "--format", "{{.Name}}").splitlines())
    format_ = '{{.Names}} {{.Label "com.docker.compose.project"}}'
    names.update(docker("ps", "-a", "--format", format_).split())
    tags = docker("image", "ls", "-a", "--format", "{{.Repository}}:{{.Tag}}").splitlines()
    if local_daemon() != identity:
        raise ValueError("Docker daemon changed during inventory")
    return identity, (frozenset(ips), frozenset(names), frozenset(tags))


def verify_request(subnet, project, occupied):
    cidr = v4(subnet)
    if cidr is None or cidr.prefixlen != 29 or not any(cidr.subnet_of(n) for n in PRIVATE):
        raise ValueError("choose one canonical private RFC1918 IPv4 /29")
    if not NAME.fullmatch(project) or project.endswith("-capture"):
        raise ValueError("choose a unique sandbox-only project beginning hs-bt-")
    subnets, names, tags = occupied
    if any(cidr.overlaps(n) for n in (*subnets, BASELINE)):
        raise ValueError("sandbox subnet overlaps an existing bridge, default pool, or route")
    if any(name == project or name.startswith((project + "_", project + "-")) for name in names):
        raise ValueError("sandbox project or resource name already exists")
    if any(tag.startswith((project + "-", project + ":")) for tag in tags):
        raise ValueError("sandbox image tag already exists")
    return cidr, cidr.network_address + 2


def package(path, project, cidr, proxy):
    # This directory contains only our reviewed build inputs, never a checkout
    # or any secrets. The approved Go source remains the first Compose file.
    original = (ROOT / "deploy/egress/squid.conf").read_text()
    config, ports = re.subn(r"^http_port .*", f"http_port {proxy}:3128", original, flags=re.M)
    config, acls = re.subn(
        r"^acl hookstride_worker src .*", f"acl hookstride_worker src {cidr}", config, flags=re.M,
    )
    if (ports, acls) != (1, 1):
        raise ValueError("unexpected baseline proxy configuration")
    dockerfile = (ROOT / "deploy/egress/Dockerfile.go-staging").read_text()
    base = dockerfile.splitlines()[0]
    if base != "FROM ubuntu/squid:6.6-24.04_beta":
        raise ValueError("review the changed base Squid image first")
    (path / "Dockerfile").write_text(base + "\nCOPY squid.conf /etc/squid/squid.conf\n")
    (path / "squid.conf").write_text(config)
    (path / "same-daemon.compose.yml").write_text(f"""name: {project}
services:
  init-schema:
    image: {project}-go:local
  go-api:
    image: {project}-go:local
  go-destination-probe:
    image: {project}-go:local
  go-worker:
    image: {project}-go:local
  config-sync:
    image: {project}-sync:local
  egress-proxy:
    image: {project}-egress:local
    build: !override
      context: {json.dumps(str(path))}
      dockerfile: Dockerfile
    networks:
      delivery-egress:
        ipv4_address: {proxy}
networks:
  delivery-egress: !override
    internal: true
    ipam:
      config:
        - subnet: {cidr}
""")


def validate_render(path, project, cidr, proxy, compose):
    files = (
        "docker-compose.go-staging.yml", "docker-compose.go-staging.braintree-sandbox.yml",
        "deployment/braintree-check/go-isolation-guard.compose.yml",
        str(path / "same-daemon.compose.yml"),
    )
    command = [*compose, "--env-file", os.devnull, "-p", project]
    for file in files:
        command.extend(("-f", file))
    fixture = fixture_environment()
    fixture.update(PATH=SYSTEM_PATH, HOME="/nonexistent")
    model = json.loads(read_command(*command, "config", "--format", "json", env=fixture))
    services, networks, volumes = (model[key] for key in ("services", "networks", "volumes"))
    types_by_service = {
        "postgres": {("volume", "go_staging_data", "/var/lib/postgresql/data")},
        "go-api": {
            ("bind", "/nonexistent/render-only/verifier_socket_dir",
             "/run/hookstride-braintree-verifier"),
            ("bind", "/nonexistent/render-only/relay_socket_dir",
             "/run/hookstride-braintree-relay"),
        },
        "braintree-sandbox-verifier": {
            ("bind", "/nonexistent/render-only/verifier_socket_dir",
             "/run/hookstride-braintree-verifier"),
        },
    }
    expected_secret_paths = {
        "braintree_verifier_token": "private_token_file",
        "braintree_relay_token": "relay_token_file",
        "braintree_sandbox_merchant_id": "merchant_id",
        "braintree_sandbox_public_key": "public_key",
        "braintree_sandbox_private_key": "private_key",
    }
    secrets = model.get("secrets", {})
    if (
        set(secrets) != set(expected_secret_paths)
        or any(secrets[name].get("external") or
               secrets[name].get("file") != f"/nonexistent/render-only/{filename}"
               for name, filename in expected_secret_paths.items())
        or any({
            (v["type"], v["source"], v["target"]) for v in service.get("volumes", [])
        } != types_by_service.get(name, set()) for name, service in services.items())
    ):
        raise ValueError("unexpected secret or host mount in sandbox stack")
    if (
        model["name"] != project or not networks or not volumes
        or any(r.get("external") or not r["name"].startswith(project + "_")
               for r in (*networks.values(), *volumes.values()))
        or any(s.get("ports") or s.get("container_name") or s.get("privileged")
               or s.get("network_mode") not in (None, "none")
               or any(s.get(k) for k in ("devices", "volumes_from", "pid", "ipc"))
               or any(k.startswith(("traefik.", "coolify.", "caddy.")) for k in s.get("labels", {}))
               for s in services.values())
        or any(services[name]["image"] != project + "-go:local"
               for name in ("init-schema", "go-api", "go-destination-probe", "go-worker"))
        or services["config-sync"]["image"] != project + "-sync:local"
        or services["egress-proxy"]["image"] != project + "-egress:local"
        or services["egress-proxy"]["build"]["context"] != str(path)
        or services["egress-proxy"]["networks"]["delivery-egress"]["ipv4_address"] != str(proxy)
        or not networks["delivery-egress"]["internal"]
        or networks["delivery-egress"]["ipam"]["config"] != [{"subnet": str(cidr)}]
        or {name for name, s in services.items() if "delivery-egress" in s.get("networks", {})}
           != {"go-worker", "go-destination-probe", "egress-proxy"}
        or services["braintree-sandbox-verifier"]["network_mode"] != "none"
        or set(services["go-api"]["networks"]) != {"control-db"}
    ):
        raise ValueError("rendered sandbox stack isolation check failed")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project", required=True)
    p.add_argument("--subnet", required=True)
    p.add_argument(
        "--maintenance-serialized", action="store_true",
        help="attest approved writer lock and no concurrent daemon restart",
    )
    p.add_argument("--output", type=Path, help="new local private directory; omit for dry-run")
    args = p.parse_args()
    if not args.maintenance_serialized:
        p.error("hold the approved maintenance lock and prevent daemon restart before preflight")
    try:
        before = inventory()
        cidr, proxy = verify_request(args.subnet, args.project, before[1])
        with tempfile.TemporaryDirectory(prefix="hs-bt-render-", dir="/tmp") as folder:
            path = Path(folder)
            package(path, args.project, cidr, proxy)
            validate_render(path, args.project, cidr, proxy, [*DOCKER, "compose"])
        if before != inventory():
            raise ValueError("host inventory changed; take a new preflight")
        if args.output is not None:
            path = args.output.resolve()
            if (
                not args.output.is_absolute() or not OUTPUT.fullmatch(str(path))
                or path != args.output
            ):
                raise ValueError("use a new absolute output path with no symlinks or special chars")
            parent = path.parent.stat()
            if parent.st_uid != 0 or parent.st_mode & 0o022:
                raise ValueError("choose a root-owned output parent with no group/world writes")
            path.mkdir(mode=0o700, exist_ok=False)
            try:
                package(path, args.project, cidr, proxy)
                validate_render(path, args.project, cidr, proxy, [*DOCKER, "compose"])
            except Exception:
                for file in FILES:
                    (path / file).unlink(missing_ok=True)
                path.rmdir()
                raise
        print("Inventory and render passed; no resources were reserved or started.")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        p.exit(1, "Preflight refused; verify local daemon, isolated names, subnet and render.\n")


if __name__ == "__main__":
    main()
