"""Owner-local DEV commissioning helper never performs real deployment actions."""

import base64
import json
import stat
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from scripts.ops import prepare_mtls_dev_commissioning as helper

REV = "a" * 40
TARGET = UUID("12345678-1234-4321-8234-123456789012")
IMAGE_ID = "sha256:" + "d" * 64


def manifest(tmp_path):
    path = tmp_path / "receipt.json"
    value = {
        "commit": REV, "run_id": "123", "run_attempt": "1",
        "images": {
            role: f"{helper.IMAGE_PREFIX}-{role}@sha256:" + "b" * 64
            for role in helper.IMAGE_ROLES
        },
    }
    path.write_text(json.dumps(value))
    return path, value


def test_manifest_exact_revision_digest_and_role(tmp_path):
    path, value = manifest(tmp_path)
    assert helper.verified_manifest(path, REV) == value["images"]
    with pytest.raises(helper.PreflightError):
        helper.verified_manifest(path, "c" * 40)
    value["images"]["go"] = value["images"]["django"]
    path.write_text(json.dumps(value))
    with pytest.raises(helper.PreflightError):
        helper.verified_manifest(path, REV)


def test_local_material_new_private_keys_never_overwrite(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(helper.Path, "home", lambda: tmp_path)
    tmp_path.chmod(0o700)
    repo = tmp_path / "repo"
    repo.mkdir()
    public_key = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    verifier = base64.urlsafe_b64encode(public_key).rstrip(b"=") + b"\n"
    output = tmp_path / "material"
    helper.prepare_material(output, verifier, repo)
    assert stat.S_IMODE(output.stat().st_mode) == 0o700
    assert stat.S_IMODE((output / "issuer/replay").stat().st_mode) == 0o700
    issuer_path = output / "issuer/issuer.key"
    attestor_path = output / "attestor/attestor.key"
    for path in (issuer_path, attestor_path):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    issuer = serialization.load_pem_private_key(issuer_path.read_bytes(), password=None)
    attestor = serialization.load_pem_private_key(attestor_path.read_bytes(), password=None)
    assert issuer.public_key().public_bytes_raw() != attestor.public_key().public_bytes_raw()
    cert = x509.load_pem_x509_certificate((output / "issuer/issuer.crt").read_bytes())
    assert cert.public_key().public_bytes_raw() == issuer.public_key().public_bytes_raw()
    assert cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    assert list(cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value) == [
        ExtendedKeyUsageOID.CLIENT_AUTH,
    ]
    assert (output / "listener/client-ca.crt").read_bytes() == (
        output / "issuer/issuer.crt"
    ).read_bytes()
    assert (output / "issuer/control-verifier").read_bytes() == verifier
    assert (output / "readiness-public/attestor-verifier").read_bytes().strip() == (
        base64.urlsafe_b64encode(attestor.public_key().public_bytes_raw()).rstrip(b"=")
    )
    assert not (output / "listener/server.key").exists()
    assert not capsys.readouterr().out
    with pytest.raises(helper.PreflightError):
        helper.prepare_material(output, verifier, repo)
    with pytest.raises(helper.PreflightError):
        helper.prepare_material(repo / "should-not-exist", verifier, repo)
    reserved = tmp_path / "live" / "mtls-dev"
    monkeypatch.setattr(helper, "PERSISTENT", reserved)
    reserved.parent.mkdir(mode=0o700)
    with pytest.raises(helper.PreflightError):
        helper.prepare_material(reserved, verifier, repo)
    assert not reserved.exists()
    reserved.mkdir(mode=0o700)
    with pytest.raises(helper.PreflightError):
        helper.prepare_material(reserved / "new", verifier, repo)
    with pytest.raises(helper.PreflightError):
        helper.prepare_material(reserved.parent, verifier, repo)
    outsider = tmp_path / "other-home"
    outsider.mkdir(mode=0o700)
    monkeypatch.setattr(helper.Path, "home", lambda: outsider)
    with pytest.raises(helper.PreflightError):
        helper.prepare_material(tmp_path / "outside-home", verifier, repo)
    assert not (tmp_path / "outside-home").exists()


def test_exact_container_rejects_image_or_revision_mismatch(tmp_path):
    _, value = manifest(tmp_path)
    image = value["images"]["go"]
    container = "a" * 12

    actual = {"id": IMAGE_ID, "networks": {"expected": {}}, "revision": REV}

    def runner(*args, **kwargs):
        if args[1] == "ps":
            return container
        if args[1] == "inspect":
            if "NetworkSettings" in args[3]:
                return json.dumps(actual["networks"])
            return f"{image}|{actual['id']}|true|{helper.GO_PROJECT}|go-api"
        return f"{IMAGE_ID}|{actual['revision']}"

    def check():
        return helper.exact_container(
            helper.GO_PROJECT, "go-api", image, REV,
            networks=("expected",), command=runner,
        )

    assert check() == container
    actual["id"] = "sha256:" + "e" * 64
    with pytest.raises(helper.PreflightError):
        check()
    actual["id"] = IMAGE_ID
    actual["revision"] = "c" * 40
    with pytest.raises(helper.PreflightError):
        check()
    actual["revision"] = REV
    actual["networks"]["foreign"] = {}
    with pytest.raises(helper.PreflightError):
        check()


def test_preflight_is_read_only_and_exact(tmp_path, monkeypatch):
    receipt, value = manifest(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    args = SimpleNamespace(
        revision=REV, repo=repo, manifest=receipt, hostname="synthetic-dev-host",
        origin="93.184.216.34", target=TARGET,
    )
    monkeypatch.setattr(helper.socket, "gethostname", lambda: args.hostname)
    monkeypatch.setattr(helper, "_root_parent", lambda path: None)
    calls = []
    go, django = helper.GO_PROJECT, helper.DJANGO_PROJECT
    ids = {
        (go, "go-api"): "a" * 12, (django, "api"): "b" * 12,
        (go, "config-sync"): "c" * 12, (go, "egress-proxy"): "d" * 12,
        (django, "egress-proxy"): "e" * 12,
    }
    services = {}
    for project, service, role, networks in (
        (go, "go-api", "go", (go, f"{go}_control-db", f"{go}_api-access",
                              helper.DASHBOARD_NETWORK)),
        (django, "api", "django", (django, f"{django}_default", helper.DASHBOARD_NETWORK,
                                   "hookstride-staging-polling-db")),
        (go, "config-sync", "go-sync", (go, f"{go}_control-db", f"{go}_source-uplink")),
        (go, "egress-proxy", "go-egress", (go, f"{go}_proxy-uplink", f"{go}_delivery-egress")),
        (django, "egress-proxy", "django-egress", (django, f"{django}_proxy_uplink",
                                                 f"{django}_egress")),
    ):
        services[ids[project, service]] = (value["images"][role], project, service, networks)

    def runner(*argv, **kwargs):
        calls.append(argv)
        if argv[:2] == ("git", "rev-parse"):
            return REV
        if argv[:2] == ("git", "status"):
            return ""
        if argv[0] == "ip":
            return json.dumps([{"addr_info": [{"local": args.origin}]}])
        if argv[:2] == ("docker", "ps"):
            service = next(value.split("=")[-1] for value in argv
                           if value.startswith("label=com.docker.compose.service="))
            project = next(value.split("=")[-1] for value in argv
                           if value.startswith("label=com.docker.compose.project="))
            return ids[project, service]
        if argv[:3] == ("docker", "image", "inspect"):
            return f"{IMAGE_ID}|{REV}"
        if argv[:2] == ("docker", "inspect"):
            if argv[-1] == helper.PROXY:
                return "true" if "State.Running" in argv[3] else json.dumps({
                    "443/tcp": [{"HostPort": "443"}],
                })
            image, project, service, networks = services[argv[-1]]
            if "NetworkSettings" in argv[3]:
                return json.dumps(dict.fromkeys(networks, {}))
            return f"{image}|{IMAGE_ID}|true|{project}|{service}"
        if argv[:2] == ("docker", "exec"):
            compile(argv[-1], "<read-only-dev-target-check>", "exec")
            return f"HOOKSTRIDE_DEV_TARGET={TARGET}"
        if argv[0] == "ss":
            return ""
        if argv[:3] == ("docker", "network", "ls"):
            return ""
        raise AssertionError(argv)

    assert helper.preflight(args, command=runner) == ids[django, "api"]
    assert len([call for call in calls if call[:3] == ("docker", "image", "inspect")]) == 5
    assert len([call for call in calls if call[:2] == ("docker", "ps")]) == 5
    assert all(not any(arg in ("create", "rm", "restart", "deploy", "grant") for arg in call)
               for call in calls)
    args.target = UUID("87654321-1234-4321-8234-123456789012")
    with pytest.raises(helper.PreflightError):
        helper.preflight(args, command=runner)


def test_exact_local_server_certificate_pair(tmp_path):
    now = datetime.now(UTC)
    key, wrong = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, helper.PUBLIC_HOST)])

    def leaf(host):
        return (
            x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .sign(key, None)
        ).public_bytes(serialization.Encoding.PEM)

    cert_path, key_path = tmp_path / "server.crt", tmp_path / "server.key"
    cert_path.write_bytes(leaf(helper.PUBLIC_HOST))
    key_path.write_bytes(helper._secret(key))
    key_path.chmod(0o600)
    helper.validate_server_material(cert_path, key_path)
    cert_path.write_bytes(leaf("api-dev.hookstride.com"))
    with pytest.raises(helper.PreflightError):
        helper.validate_server_material(cert_path, key_path)
    cert_path.write_bytes(leaf(helper.PUBLIC_HOST))
    key_path.write_bytes(helper._secret(wrong))
    with pytest.raises(helper.PreflightError):
        helper.validate_server_material(cert_path, key_path)
    key_path.write_bytes(helper._secret(key))
    key_path.chmod(0o644)
    with pytest.raises(helper.PreflightError):
        helper.validate_server_material(cert_path, key_path)
