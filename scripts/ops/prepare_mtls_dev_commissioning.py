#!/usr/bin/env python3
"""Read-only exact DEV mTLS commissioning preflight and optional owner-local materials.

No DNS, firewall, Docker deployment, database grants, paid plan or customer
records are changed. The optional material step creates only a NEW private
owner-local directory, never prints keys or installs anything on the host.
"""

import argparse
import base64
import ipaddress
import json
import os
import re
import socket
import stat
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

GO_PROJECT = "7lbpuzmgtypztq60rzkofsjd"
DJANGO_PROJECT = "axsrfycxktwbug2rufla5wyh"
PROXY = "coolify-proxy"
DB = "hookstride_go_staging"
PUBLIC_HOST = "mtls-dev.hookstride.com"
PERSISTENT = Path("/var/lib/hookstride/mtls-dev")
NETWORKS = ("hookstride-mtls-issuer-staging", "hookstride-mtls-readiness-staging")
IMAGE_PREFIX = "ghcr.io/quarj0/hookstride-staging"
IMAGE_ROLES = ("django", "django-egress", "go", "go-sync", "go-egress")
IMAGE = re.compile(r"ghcr\.io/quarj0/hookstride-staging-[a-z-]+@sha256:[a-f0-9]{64}\Z")
REVISION = re.compile(r"[a-f0-9]{40}\Z")
CONTAINER_ID = re.compile(r"[a-f0-9]{12,64}\Z")
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}\Z")
DASHBOARD_NETWORK = "hookstride-staging-go-history"
PORT_CONFLICT = re.compile(r"(?:\]:|:)8443\Z")
VERIFIER = re.compile(r"[a-zA-Z0-9_-]{43}\Z")


class PreflightError(RuntimeError):
    pass


def run(*argv, cwd=None, timeout=20):
    # Capture output privately, never dump docker inspect, DB errors or
    # environment values. Call sites use only narrowly selected fields.
    process = subprocess.run(
        argv, cwd=cwd, timeout=timeout, check=False, text=True,
        capture_output=True,
    )
    if process.returncode:
        raise PreflightError("A required local preflight command failed.")
    return process.stdout.strip()


def require(condition, message):
    if not condition:
        raise PreflightError(message)


def verified_manifest(path, revision):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size <= 16384,
            "Use the exact verified staging image receipt, not a symlink or oversized file.")
    value = json.loads(path.read_bytes())
    require(isinstance(value, dict) and set(value) == {"commit", "run_id", "run_attempt", "images"},
            "Unexpected staging image receipt.")
    require(value["commit"] == revision and all(
        isinstance(value[field], str) and value[field].isdigit() and int(value[field]) > 0
        for field in ("run_id", "run_attempt")
    ), "Staging image receipt does not match the expected reviewed revision.")
    images = value["images"]
    require(
        isinstance(images, dict) and set(images) == set(IMAGE_ROLES), "Incomplete image receipt."
    )
    for role, image in images.items():
        require(isinstance(image, str) and IMAGE.fullmatch(image)
                and image.startswith(f"{IMAGE_PREFIX}-{role}@sha256:"),
                "Expected exact immutable staging registry image digest.")
    return images


def exact_container(project, service, image, revision, *, networks, command=run):
    require(bool(IMAGE.fullmatch(image)), "Expected immutable DEV registry digest is required.")
    result = command(
        "docker", "ps", "--filter", f"label=com.docker.compose.project={project}",
        "--filter", f"label=com.docker.compose.service={service}", "--format", "{{.ID}}",
    ).splitlines()
    require(len(result) == 1 and CONTAINER_ID.fullmatch(result[0]),
            "Expected exactly one running DEV service.")
    container = result[0]
    observed = command(
        "docker", "inspect", "--format",
        '{{.Config.Image}}|{{.Image}}|{{.State.Running}}|'
        '{{index .Config.Labels "com.docker.compose.project"}}|'
        '{{index .Config.Labels "com.docker.compose.service"}}', container,
    )
    pinned = command(
        "docker", "image", "inspect", "--format",
        '{{.Id}}|{{index .Config.Labels "org.opencontainers.image.revision"}}', image,
    ).split("|")
    require(len(pinned) == 2 and IMAGE_ID.fullmatch(pinned[0]) and pinned[1] == revision,
            "Pinned immutable image identity or revision does not match.")
    require(observed == f"{image}|{pinned[0]}|true|{project}|{service}",
            "Running service identity or actual immutable image ID does not match.")
    attached = json.loads(command("docker", "inspect", "--format",
                                  "{{json .NetworkSettings.Networks}}", container))
    require(isinstance(attached, dict) and set(attached) == set(networks),
            "Running DEV service network role differs from reviewed topology.")
    return container


def _origin_address(value):
    address = ipaddress.ip_address(value)
    require(address.is_global and not address.is_multicast and not address.is_unspecified,
            "Exact approved public DEV origin IP is required.")
    return str(address)


def _root_parent(path):
    # A persistent replay/key directory may never be a symlink, world-writable
    # parent, or user-controlled substitute. Preflight does not create paths.
    for current in (*reversed(path.parents), path):
        if not current.exists() and not current.is_symlink():
            continue
        info = current.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                "Persistent mount parent is not root-controlled.")


def verify_dev_target(sync, expected, *, command=run):
    code = (
        "import os, psycopg;"
        "from apps.billing.go_escrow import _target_identity;"
        "p=os.environ.get('HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD');"
        "c=psycopg.connect(os.environ['HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL'],"
        "autocommit=True,connect_timeout=5,**({'password':p} if p else {}));"
        "\nif c.info.dbname!='hookstride_go_staging':"
        " raise RuntimeError('unexpected dev database')\n"
        "print('HOOKSTRIDE_DEV_TARGET='+str(_target_identity(c)));c.close()"
    )
    lines = command("docker", "exec", sync, "python", "manage.py", "shell", "-c", code).splitlines()
    found = [line.removeprefix("HOOKSTRIDE_DEV_TARGET=") for line in lines
             if line.startswith("HOOKSTRIDE_DEV_TARGET=")]
    require(found == [str(expected)], "Go staging database identity does not match.")


def preflight(args, *, command=run):
    require(bool(REVISION.fullmatch(args.revision)), "Expected exact reviewed Git SHA is required.")
    require(command("git", "rev-parse", "HEAD", cwd=args.repo) == args.revision,
            "Checkout is not the exact reviewed merged source.")
    require(not command("git", "status", "--porcelain", "--untracked-files=normal", cwd=args.repo),
            "Tracked checkout has uncommitted changes.")
    require(socket.gethostname() == args.hostname, "Unexpected operator host identity.")
    origin = _origin_address(args.origin)
    addresses = json.loads(command("ip", "-j", "address", "show"))
    actual = {
        str(ipaddress.ip_address(entry["local"]))
        for interface in addresses for entry in interface.get("addr_info", [])
        if "local" in entry
    }
    require(origin in actual, "Approved origin IP is not a local interface; review NAT separately.")
    images = verified_manifest(args.manifest, args.revision)
    go = GO_PROJECT
    django = DJANGO_PROJECT
    exact_container(
        go, "go-api", images["go"], args.revision,
        networks=(go, f"{go}_control-db", f"{go}_api-access", DASHBOARD_NETWORK),
        command=command,
    )
    api = exact_container(
        django, "api", images["django"], args.revision,
        networks=(django, f"{django}_default", DASHBOARD_NETWORK, "hookstride-staging-polling-db"),
        command=command,
    )
    sync = exact_container(
        go, "config-sync", images["go-sync"], args.revision,
        networks=(go, f"{go}_control-db", f"{go}_source-uplink"), command=command,
    )
    exact_container(
        go, "egress-proxy", images["go-egress"], args.revision,
        networks=(go, f"{go}_proxy-uplink", f"{go}_delivery-egress"), command=command,
    )
    exact_container(
        django, "egress-proxy", images["django-egress"], args.revision,
        networks=(django, f"{django}_proxy_uplink", f"{django}_egress"), command=command,
    )
    verify_dev_target(sync, args.target, command=command)
    require(command("docker", "inspect", "--format", "{{.State.Running}}", PROXY) == "true",
            "Expected Coolify proxy is not running.")
    ports = json.loads(command(
        "docker", "inspect", "--format", "{{json .HostConfig.PortBindings}}", PROXY,
    ))
    require(
        isinstance(ports, dict) and any(row.get("HostPort") == "443"
                                        for row in (ports.get("443/tcp") or [])),
        "Ordinary HTTPS proxy binding is not the expected existing 443 entrypoint.",
    )
    require(not any(row.get("HostPort") == "8443" for bindings in ports.values()
                    for row in (bindings or [])),
            "Dedicated port is already published; do not overwrite existing topology.")
    listeners = command("ss", "-H", "-lnt").splitlines()
    require(not any(PORT_CONFLICT.search(line.split()[3]) for line in listeners
                    if len(line.split()) >= 4), "Dedicated port 8443 is already bound.")
    _root_parent(PERSISTENT)
    # Existing dedicated networks are never blindly modified or reused.
    names = command("docker", "network", "ls", "--format", "{{.Name}}").splitlines()
    for network in NETWORKS:
        if network in names:
            observed = command("docker", "network", "inspect", "--format",
                               "{{.Internal}}|{{len .Containers}}", network)
            require(observed == "true|0", "Existing dedicated network is not empty and internal.")
    return api


def validate_server_material(cert_file, key_file):
    """Local identity/key validation, not proof of public server trust."""
    for path, limit in ((cert_file, 65536), (key_file, 32768)):
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit,
                "Invalid dedicated server material file.")
    require(not key_file.lstat().st_mode & 0o077, "Server key must be private (0600).")
    cert = x509.load_pem_x509_certificates(cert_file.read_bytes())[0]
    key = serialization.load_pem_private_key(key_file.read_bytes(), password=None)
    require(
        isinstance(key, Ed25519PrivateKey)
        or isinstance(key, rsa.RSAPrivateKey) and key.key_size >= 2048
        or isinstance(key, ec.EllipticCurvePrivateKey)
        and isinstance(key.curve, (ec.SECP256R1, ec.SECP384R1, ec.SECP521R1)),
        "Unsupported dedicated server private key type.",
    )
    now = datetime.now(UTC)
    # Ubuntu 24.04 ships cryptography 41. Its naive certificate times are UTC.
    if hasattr(cert, "not_valid_before_utc"):
        start, end = cert.not_valid_before_utc, cert.not_valid_after_utc
    else:
        start = cert.not_valid_before.replace(tzinfo=UTC)
        end = cert.not_valid_after.replace(tzinfo=UTC)
    names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    require(PUBLIC_HOST in names.get_values_for_type(x509.DNSName)
            and ExtendedKeyUsageOID.SERVER_AUTH in eku
            and start <= now < end,
            "Public server certificate is not valid for the exact dedicated DEV hostname.")
    try:
        basic = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound:
        basic = None
    require(basic is None or not basic.ca, "Server certificate must be a non-CA leaf.")
    format_args = (serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    require(
        cert.public_key().public_bytes(*format_args) == key.public_key().public_bytes(*format_args),
        "Dedicated server certificate and private key do not match.",
    )


def public_control_verifier(api, *, command=run):
    code = (
        "from apps.destinations.inbound_mtls_issuer import issuer_authorizer,_b64;"
        "print('HOOKSTRIDE_PUBLIC_VERIFIER='+"
        "_b64(issuer_authorizer().public_key().public_bytes_raw()))"
    )
    lines = command("docker", "exec", api, "python", "manage.py", "shell", "-c", code).splitlines()
    values = [line.removeprefix("HOOKSTRIDE_PUBLIC_VERIFIER=") for line in lines
              if line.startswith("HOOKSTRIDE_PUBLIC_VERIFIER=")]
    require(len(values) == 1 and VERIFIER.fullmatch(values[0]),
            "Current DEV control public verifier unavailable.")
    return values[0].encode("ascii") + b"\n"


def _write_new(path, raw, mode):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "wb") as stream:
        os.fchmod(stream.fileno(), mode)
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _secret(key):
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def prepare_material(output, verifier, repo):
    """A new owner-local bundle only. Existing material is never overwritten."""
    raw_output = output.absolute()
    require(not raw_output.is_symlink(), "Material output cannot be a symlink.")
    output = raw_output.parent.resolve(strict=True) / raw_output.name
    require(not output.is_relative_to(repo.resolve()),
            "Keep all material outside the source checkout.")
    reserved = PERSISTENT.resolve()
    require(not output.is_relative_to(reserved) and not reserved.is_relative_to(output),
            "Never prepare material in or above the reserved live commissioning mount.")
    home = Path.home().resolve(strict=True)
    require(output.is_relative_to(home) and output != home,
            "Material output must stay within the executing owner's private home.")
    current = output.parent
    while True:
        parent = current.lstat()
        require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.geteuid()
                and not parent.st_mode & 0o022, "Material parent is not owner-controlled.")
        if current == home:
            break
        current = current.parent
    require(not output.parent.lstat().st_mode & 0o077,
            "Material output requires a private parent directory (0700).")
    require(not output.exists() and not output.is_symlink(), "Material output must be new.")
    require(isinstance(verifier, bytes) and VERIFIER.fullmatch(verifier.decode("ascii").strip()),
            "A current exact DEV public control verifier is required.")
    decoded = base64.urlsafe_b64decode(verifier.strip() + b"=")
    require(
        len(decoded) == 32 and base64.urlsafe_b64encode(decoded).rstrip(b"=") == verifier.strip(),
        "DEV verifier must use canonical Ed25519 public key encoding.",
    )
    output.mkdir(mode=0o700)
    for folder in ("issuer", "issuer/replay", "listener", "attestor", "readiness-public"):
        (output / folder).mkdir(mode=0o700)
    # Separate private keys and audiences. The CA is a disposable DEV client
    # trust anchor, never a server TLS certificate and never a customer key.
    ca_key, attestor = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    now = datetime.now(UTC)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Hookstride DEV client issuer")])
    ca = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=90))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False), True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), False)
        .sign(ca_key, algorithm=None)
    )
    public_ca = ca.public_bytes(serialization.Encoding.PEM)
    public_attestor = base64.urlsafe_b64encode(
        attestor.public_key().public_bytes_raw()
    ).rstrip(b"=")
    _write_new(output / "issuer/issuer.key", _secret(ca_key), 0o600)
    _write_new(output / "issuer/issuer.crt", public_ca, 0o644)
    _write_new(output / "issuer/control-verifier", verifier, 0o644)
    _write_new(output / "listener/client-ca.crt", public_ca, 0o644)
    _write_new(output / "attestor/attestor.key", _secret(attestor), 0o600)
    _write_new(output / "readiness-public/attestor-verifier", public_attestor + b"\n", 0o644)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--hostname", required=True)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--target", type=UUID, required=True)
    parser.add_argument("--server-cert", type=Path)
    parser.add_argument("--server-key", type=Path)
    parser.add_argument("--prepare-dir", type=Path)
    parser.add_argument("--confirm-dev-material", action="store_true")
    args = parser.parse_args(argv)
    if bool(args.server_cert) != bool(args.server_key):
        parser.error("Dedicated server certificate and key must be supplied together.")
    if bool(args.prepare_dir) != args.confirm_dev_material:
        parser.error("A new local output and explicit DEV material confirmation go together.")
    try:
        api = preflight(args)
        if args.server_cert:
            validate_server_material(args.server_cert, args.server_key)
        if args.prepare_dir:
            prepare_material(args.prepare_dir, public_control_verifier(api), args.repo)
    except PreflightError as error:
        # Only locally defined check descriptions. Never print command output.
        print(f"DEV mTLS preflight stopped. {error}")
        return 1
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError,
            x509.ExtensionNotFound, UnsupportedAlgorithm):
        print("DEV mTLS preflight/material preparation failed closed; no live change was made.")
        return 1
    print("PASS: exact DEV source, host, immutable services, target, proxy and port preflight.")
    if args.prepare_dir:
        print("Prepared new private DEV material bundle locally; no private material printed.")
    print("No DNS, firewall, database grant, service deployment or customer action performed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
