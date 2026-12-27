"""mTLS readiness checks require exact positive and negative evidence."""

import http.client
import json
import socket
import ssl
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from scripts.ops import mtls_staging_edge_probe as probe


def test_exact_probe_contract(monkeypatch):
    token = "whmtls_" + "a" * 64
    calls = []
    health = []

    def call(ctx, value):
        calls.append((ctx, value))
        if ctx in ("untrusted", "missing"):
            exc = ssl.SSLError("certificate required")
            exc.reason = "TLSV13_ALERT_CERTIFICATE_REQUIRED"
            raise exc
        if ctx == "correct" and value == token:
            return 400, {"detail": probe.PARSE_ERROR}
        return 401, {"detail": "invalid API key"}

    monkeypatch.setattr(probe, "call", call)
    monkeypatch.setattr(probe, "ordinary_health", lambda: health.append(True))
    probe.verify(token, "correct", "trusted-wrong", "untrusted", "missing")
    assert [name for name, _ in calls] == [
        "correct", "correct", "trusted-wrong", "untrusted", "missing",
    ]
    assert calls[0][1] == calls[2][1] == token
    assert all(calls[i][1] != token for i in (1, 3, 4))
    assert health == [True]


@pytest.mark.parametrize("status", [200, 201, 202, 401, 403, 404, 503])
def test_non_parse_response_cannot_pass(monkeypatch, status):
    monkeypatch.setattr(probe, "call", lambda *_: (status, {"detail": probe.PARSE_ERROR}))
    with pytest.raises(probe.ProbeFailure):
        probe.verify("whmtls_" + "a" * 64, None, None, None, None)


def test_untrusted_server_is_not_evidence_of_client_gate(monkeypatch):
    def wrong_server(*_):
        raise ssl.SSLCertVerificationError("server identity failed")

    monkeypatch.setattr(probe, "call", wrong_server)
    with pytest.raises(probe.ProbeFailure):
        probe.require_tls_denial(None, "invalid")


def test_http_rejection_is_not_tls_gate(monkeypatch):
    monkeypatch.setattr(probe, "call", lambda *_: (401, {"detail": "invalid API key"}))
    with pytest.raises(probe.ProbeFailure):
        probe.require_tls_denial(None, "invalid")


def test_attestation_requires_real_instance_from_authenticated_parser(monkeypatch):
    token = "whmtls_" + "a" * 64
    instance = "b" * 64
    approved = "93.184.216.34"
    positives = []

    def call(ctx, value, *, witness=False, origin=None, resolve_dns=False):
        assert origin == approved
        if ctx == "correct" and value == token:
            assert witness
            positives.append(resolve_dns)
            return 400, {"detail": probe.PARSE_ERROR}, instance
        return 401, {"detail": "invalid API key"}

    monkeypatch.setattr(probe, "verify_dns_origin", lambda origin: approved)
    monkeypatch.setattr(probe, "call", call)
    monkeypatch.setattr(probe, "ordinary_health", lambda: None)
    monkeypatch.setattr(probe, "require_tls_denial", lambda *_, **kw: None)
    assert probe.verify(
        token, "correct", "trusted-wrong", "untrusted", "missing",
        attest=True, origin=approved,
    ) == instance
    assert positives == [True, False]

    monkeypatch.setattr(probe, "call", lambda *_, **kw: (400, {"detail": probe.PARSE_ERROR}))
    with pytest.raises(probe.ProbeFailure):
        probe.verify(
            token, "correct", "trusted-wrong", "untrusted", "missing",
            attest=True, origin=approved,
        )

    def different_instance(*_, resolve_dns=False, **kw):
        return 400, {"detail": probe.PARSE_ERROR}, ("b" if resolve_dns else "c") * 64

    monkeypatch.setattr(probe, "call", different_instance)
    with pytest.raises(probe.ProbeFailure):
        probe.verify(
            token, "correct", "trusted-wrong", "untrusted", "missing",
            attest=True, origin=approved,
        )


def test_exact_approved_dns_set_and_variation(monkeypatch):
    approved = "93.184.216.34"

    def record(address):
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        sockaddr = (
            (address, probe.PORT, 0, 0) if family == socket.AF_INET6 else (address, probe.PORT)
        )
        return family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr

    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *_, **kw: [record(approved), record(approved)]
    )
    assert probe.verify_dns_origin(approved) == approved
    # A later resolution with a new A or AAAA fails closed, not an arbitrary
    # approved literal address plus an untested DNS origin.
    for values in (
        [],
        ["1.1.1.1"],
        [approved, "1.1.1.1"],
        [approved, "2606:4700:4700::1111"],
    ):
        monkeypatch.setattr(socket, "getaddrinfo", lambda *_, values=values, **kw: [
            record(value) for value in values
        ])
        with pytest.raises(probe.ProbeFailure):
            probe.verify_dns_origin(approved)


@pytest.fixture
def ordinary_tls_fixture(tmp_path):
    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "disposable origin CA")])
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, probe.ORDINARY_HOST)])
    ca = (
        x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False), True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False)
        .sign(ca_key, hashes.SHA256())
    )
    leaf = (
        x509.CertificateBuilder().subject_name(leaf_name).issuer_name(ca_name)
        .public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(probe.ORDINARY_HOST)]), False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
        .add_extension(
            x509.KeyUsage(True, False, False, False, False, False, False, False, False), True,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    ca_path, cert_path, key_path = (tmp_path / name for name in ("ca.pem", "leaf.pem", "leaf.key"))
    ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    cert_path.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(leaf_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))
    key_path.chmod(0o600)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.server.seen.append((
                self.path, self.headers.get("Host"), self.headers.get("Authorization"),
            ))
            status, data, headers = self.server.responses(self.path)
            body = json.dumps(data).encode()
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    @contextmanager
    def serve(responses):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.responses, server.seen = responses, []
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(cert_path, key_path)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    return serve, lambda: ssl.create_default_context(cafile=ca_path)


def test_actual_direct_sni_and_literal_ip_denial(ordinary_tls_fixture):
    serve, client_context = ordinary_tls_fixture
    with serve(lambda path: (403, {"detail": "direct origin denied"}, {})) as origin:
        port = origin.server_address[1]
        for sni in (probe.ORDINARY_HOST, None):
            for path in ("/api/v2/health/", "/control/v2/me/"):
                probe.direct_ordinary_denial(
                    "127.0.0.1", path, sni=sni, port=port, tls_context=client_context(),
                )
        assert len(origin.seen) == 4
        assert all(host == probe.ORDINARY_HOST and auth is None for _, host, auth in origin.seen)
    with serve(lambda path: (200, {"status": "ordinary origin exposed"}, {})) as origin:
        with pytest.raises(probe.ProbeFailure):
            probe.direct_ordinary_denial(
                "127.0.0.1", "/api/v2/health/", sni=probe.ORDINARY_HOST,
                port=origin.server_address[1], tls_context=client_context(),
            )
        with pytest.raises(probe.ProbeFailure):
            probe.direct_ordinary_denial(
                "127.0.0.1", "/api/v2/health/", sni=probe.ORDINARY_HOST,
                port=origin.server_address[1],
            )


def test_actual_separate_proxied_health_and_control_boundary(ordinary_tls_fixture, monkeypatch):
    serve, client_context = ordinary_tls_fixture

    def responses(path):
        if path == "/api/v2/health/":
            return 200, {"status": "ok"}, {"X-Hookstride-Data-Plane": "go"}
        return 401, {"detail": "Authentication credentials were not provided."}, {}

    with serve(responses) as proxied:
        original = http.client.HTTPSConnection

        class LocalHTTPSConnection(original):
            def __init__(self, host, port, **kwargs):
                super().__init__(host, port, context=client_context(), **kwargs)

            def connect(self):
                raw = socket.create_connection(proxied.server_address, timeout=3)
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)

        monkeypatch.setattr(
            probe, "http",
            SimpleNamespace(client=SimpleNamespace(HTTPSConnection=LocalHTTPSConnection)),
        )
        probe.ordinary_health()
        probe.ordinary_control_boundary()
        assert [path for path, _, _ in proxied.seen] == ["/api/v2/health/", "/control/v2/me/"]
        assert all(auth is None for _, _, auth in proxied.seen)


@pytest.mark.parametrize("invalid", ["127.0.0.1", "169.254.1.1", "10.0.0.1", "::1", "224.0.0.1"])
def test_attestation_rejects_nonpublic_origin_before_network(invalid):
    with pytest.raises(probe.ProbeFailure):
        probe.verify_ordinary_origin(invalid)


def test_actual_pinned_tls_peer_and_dns_connection(ordinary_tls_fixture, monkeypatch):
    serve, client_context = ordinary_tls_fixture
    with serve(lambda path: (200, {"status": "ok"}, {})) as origin:
        port = origin.server_address[1]
        direct = probe._PinnedHTTPSConnection(
            probe.ORDINARY_HOST, port, "127.0.0.1", context=client_context(), timeout=3,
        )
        try:
            direct.request("GET", "/")
            assert direct.getresponse().status == 200
        finally:
            direct.close()
        connect = socket.create_connection
        targets = []

        def synthetic_dns(address, *args, **kwargs):
            targets.append(address)
            return connect(origin.server_address, *args, **kwargs)

        monkeypatch.setattr(socket, "create_connection", synthetic_dns)
        dns = probe._PinnedHTTPSConnection(
            probe.ORDINARY_HOST, port, "127.0.0.1", resolve_dns=True,
            context=client_context(), timeout=3,
        )
        try:
            dns.request("GET", "/")
            assert dns.getresponse().status == 200
            assert targets[-1] == (probe.ORDINARY_HOST, port)
        finally:
            dns.close()
        wrong = probe._PinnedHTTPSConnection(
            probe.ORDINARY_HOST, port, "127.0.0.2", resolve_dns=True,
            context=client_context(), timeout=3,
        )
        try:
            with pytest.raises(probe.ProbeFailure):
                wrong.request("GET", "/")
        finally:
            wrong.close()
