"""Non-event commissioning check of the dedicated development mTLS edge.

This verifies the listener and an exact disposable binding, not delivery or
global readiness. It deliberately sends invalid JSON; no event can be accepted.
No proxy environment variables, redirects, customer keys or response body logs.
"""

import argparse
import base64
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import stat
import tempfile
import time
from hashlib import sha256
from pathlib import Path

HOST = "mtls-dev.hookstride.com"
PORT = 8443
ORDINARY_HOST = "api-dev.hookstride.com"
DIRECT_DENIALS = frozenset({
    "TLSV13_ALERT_CERTIFICATE_REQUIRED", "TLSV1_ALERT_UNRECOGNIZED_NAME",
    "TLSV1_ALERT_ACCESS_DENIED",
})
PATH = "/api/v2/events/"
ERROR = "mTLS staging edge proof failed; no runtime was activated."
PARSE_ERROR = "expected one JSON request matching the event schema"
DENIALS = frozenset({
    "TLSV13_ALERT_CERTIFICATE_REQUIRED",
    "TLSV1_ALERT_UNKNOWN_CA",
    "SSLV3_ALERT_BAD_CERTIFICATE",
    "SSLV3_ALERT_HANDSHAKE_FAILURE",
})


class ProbeFailure(RuntimeError):
    pass


def private_file(path):
    info = Path(path).stat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > 32768:
        raise ProbeFailure(ERROR)
    return path


def context(cert=None, key=None):
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if cert and key:
        ctx.load_cert_chain(cert, private_file(key))
    return ctx


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Exact literal peer, but still authenticate the dedicated DNS SNI/cert."""

    def __init__(self, host, port, origin, *, resolve_dns=False, **kwargs):
        super().__init__(host, port, **kwargs)
        self.origin = origin
        self.resolve_dns = resolve_dns

    def connect(self):
        target = self.host if self.resolve_dns else self.origin
        connection = socket.create_connection((target, self.port), self.timeout)
        try:
            peer = str(ipaddress.ip_address(connection.getpeername()[0]))
            if peer != self.origin:
                raise ProbeFailure(ERROR)
            self.sock = self._context.wrap_socket(connection, server_hostname=self.host)
            if str(ipaddress.ip_address(self.sock.getpeername()[0])) != self.origin:
                self.sock.close()
                raise ProbeFailure(ERROR)
        except BaseException:
            connection.close()
            raise


def verify_dns_origin(origin):
    """DEV rehearsal allows exactly one separately approved DNS-only address."""
    origin = _verified_origin_address(origin)
    records = socket.getaddrinfo(
        HOST, PORT, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM,
        proto=socket.IPPROTO_TCP,
    )
    if not records or len(records) > 8:
        raise ProbeFailure(ERROR)
    addresses = {str(ipaddress.ip_address(record[4][0])) for record in records}
    if addresses != {origin}:
        raise ProbeFailure(ERROR)
    return origin


def call(ctx, token, *, witness=False, origin=None, resolve_dns=False):
    # Direct HTTPSConnection avoids environment-defined proxies or redirects.
    conn = (
        _PinnedHTTPSConnection(HOST, PORT, origin, resolve_dns=resolve_dns, context=ctx, timeout=8)
        if origin else http.client.HTTPSConnection(HOST, PORT, context=ctx, timeout=8)
    )
    try:
        conn.request(
            "POST", PATH, body=b"{",
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
                "Cache-Control": "no-store",
            },
        )
        response = conn.getresponse()
        if response.getheader("X-Hookstride-Data-Plane") != "go":
            raise ProbeFailure(ERROR)
        body = response.read(1025)
        if len(body) > 1024:
            raise ProbeFailure(ERROR)
        result = (response.status, json.loads(body))
        if not witness:
            return result
        instances = [value for name, value in response.getheaders()
                     if name.casefold() == "x-hookstride-mtls-edge-instance"]
        if len(instances) != 1 or not re.fullmatch(r"[a-f0-9]{64}", instances[0]):
            raise ProbeFailure(ERROR)
        return (*result, instances[0])
    finally:
        conn.close()


def ordinary_health():
    conn = http.client.HTTPSConnection(ORDINARY_HOST, 443, timeout=8)
    try:
        conn.request("GET", "/api/v2/health/", headers={"Cache-Control": "no-store"})
        response = conn.getresponse()
        if (
            response.status != 200
            or response.getheader("X-Hookstride-Data-Plane") != "go"
        ):
            raise ProbeFailure(ERROR)
    finally:
        conn.close()


def ordinary_control_boundary():
    conn = http.client.HTTPSConnection(ORDINARY_HOST, 443, timeout=8)
    try:
        conn.request("GET", "/control/v2/me/", headers={"Cache-Control": "no-store"})
        response = conn.getresponse()
        body = response.read(1025)
        if response.status != 401 or len(body) > 1024:
            raise ProbeFailure(ERROR)
        if json.loads(body) != {"detail": "Authentication credentials were not provided."}:
            raise ProbeFailure(ERROR)
    finally:
        conn.close()


def direct_ordinary_denial(origin, path, *, sni, port=443, tls_context=None):
    """Direct TCP, never environment proxy, no credentials or redirect.

    The literal-IP/no-SNI variant still verifies the certificate chain. A
    hostname mismatch, untrusted certificate, timeout, unrelated 404 or
    general network error alone is not proof of origin denial.
    """
    ctx = tls_context or ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if sni is None:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_REQUIRED
    try:
        connection = socket.create_connection((origin, port), timeout=5)
    except ConnectionRefusedError:
        return
    try:
        with connection, ctx.wrap_socket(connection, server_hostname=sni) as secured:
            secured.settimeout(5)
            secured.sendall(
                f"GET {path} HTTP/1.1\r\nHost: {ORDINARY_HOST}\r\n"
                "Connection: close\r\nCache-Control: no-store\r\n\r\n".encode("ascii")
            )
            response = http.client.HTTPResponse(secured)
            try:
                response.begin()
                if response.status not in (403, 421):
                    raise ProbeFailure(ERROR)
            finally:
                response.close()
    except ssl.SSLError as exc:
        if not isinstance(exc, ssl.SSLCertVerificationError) and exc.reason in DIRECT_DENIALS:
            return
        raise ProbeFailure(ERROR) from None


def _verified_origin_address(origin):
    address = ipaddress.ip_address(origin)
    if not address.is_global or address.is_multicast or address.is_unspecified:
        raise ProbeFailure(ERROR)
    return str(address)


def verify_ordinary_origin(origin):
    """Only a separately verified, operator-owned exact public origin IP."""
    normalized = _verified_origin_address(origin)
    for mode in (ORDINARY_HOST, None):
        for route in ("/api/v2/health/", "/control/v2/me/"):
            direct_ordinary_denial(normalized, route, sni=mode)
    ordinary_health()
    ordinary_control_boundary()
    return sha256(normalized.encode("ascii")).hexdigest()


def require_tls_denial(ctx, invalid, *, origin=None):
    try:
        if origin:
            call(ctx, invalid, origin=origin)
        else:
            call(ctx, invalid)
    except ssl.SSLError as exc:
        # A name mismatch, unreachable service, or untrusted server is not
        # proof that the intended listener rejected a client certificate.
        if not isinstance(exc, ssl.SSLCertVerificationError) and exc.reason in DENIALS:
            return
        raise ProbeFailure(ERROR) from None
    raise ProbeFailure(ERROR)


def verify(token, correct, trusted_wrong, untrusted, missing, *, attest=False, origin=None):
    if not re.fullmatch(r"whmtls_[a-f0-9]{64}", token):
        raise ProbeFailure(ERROR)
    wrong_token = "whmtls_" + secrets.token_hex(32)
    if attest:
        origin = verify_dns_origin(origin)
        public = call(correct, token, witness=True, origin=origin, resolve_dns=True)
        positive = call(correct, token, witness=True, origin=origin)
        if public != positive:
            raise ProbeFailure(ERROR)
    else:
        positive = call(correct, token)
    if (
        wrong_token == token or positive[:2] != (400, {"detail": PARSE_ERROR})
        or attest and (len(positive) != 3 or not isinstance(positive[2], str)
                       or not re.fullmatch(r"[a-f0-9]{64}", positive[2]))
    ):
        raise ProbeFailure(ERROR)
    options = {"origin": origin} if attest else {}
    if call(correct, wrong_token, **options) != (401, {"detail": "invalid API key"}):
        raise ProbeFailure(ERROR)
    if call(trusted_wrong, token, **options) != (401, {"detail": "invalid API key"}):
        raise ProbeFailure(ERROR)
    # Use only the invalid token when challenging the TLS gate itself.
    require_tls_denial(untrusted, wrong_token, **options)
    require_tls_denial(missing, wrong_token, **options)
    ordinary_health()
    return positive[2] if attest else None


def _b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def write_attestation(instance, origin_digest, key_path, output_path):
    """Write a bounded public edge lease *only after* the actual TLS probe.

    The operator signing key stays in a private file, never a public mount.
    The signed lease contains no client identity, token or customer data.
    """
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    if (
        not isinstance(instance, str) or not re.fullmatch(r"[a-f0-9]{64}", instance)
        or not isinstance(origin_digest, str) or not re.fullmatch(r"[a-f0-9]{64}", origin_digest)
    ):
        raise ProbeFailure(ERROR)
    key = load_pem_private_key(Path(private_file(key_path)).read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ProbeFailure(ERROR)
    now = int(time.time())
    payload = json.dumps({
        "checked_at": now, "expires_at": now + 120, "host": HOST, "port": PORT,
        "instance": instance, "version": "hookstride.mtls-edge.v1",
        "ordinary_origin_sha256": origin_digest, "direct_origin_denied": True,
    }, separators=(",", ":"), sort_keys=True).encode("ascii")
    signed = json.dumps({
        "payload": _b64(payload),
        "signature": _b64(key.sign(b"hookstride:mtls-edge-attestation:v1\x00" + payload)),
    }, separators=(",", ":"), sort_keys=True).encode("ascii")
    output = Path(output_path)
    with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".mtls-edge-", delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(signed)
            file.flush()
            os.fchmod(file.fileno(), 0o644)
            os.fsync(file.fileno())
            os.replace(temporary, output)
            directory = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable-dev", action="store_true", required=True)
    parser.add_argument("--token-file", required=True)
    parser.add_argument("--attestation-key-file")
    parser.add_argument("--attestation-output")
    parser.add_argument("--ordinary-origin-ip")
    for name in ("correct", "trusted-wrong", "untrusted"):
        parser.add_argument(f"--{name}-cert", required=True)
        parser.add_argument(f"--{name}-key", required=True)
    args = parser.parse_args(argv)
    if len({bool(args.attestation_key_file), bool(args.attestation_output),
            bool(args.ordinary_origin_ip)}) != 1:
        parser.error("attestation key, public output and verified ordinary origin IP go together")
    try:
        if args.ordinary_origin_ip:
            _verified_origin_address(args.ordinary_origin_ip)
        token = Path(private_file(args.token_file)).read_text(encoding="ascii").strip()
        instance = verify(
            token,
            context(args.correct_cert, args.correct_key),
            context(args.trusted_wrong_cert, args.trusted_wrong_key),
            context(args.untrusted_cert, args.untrusted_key),
            context(),
            attest=bool(args.attestation_key_file), origin=args.ordinary_origin_ip,
        )
        if args.attestation_key_file:
            origin_digest = verify_ordinary_origin(args.ordinary_origin_ip)
            verify_dns_origin(args.ordinary_origin_ip)
            write_attestation(instance, origin_digest, args.attestation_key_file,
                              args.attestation_output)
    except (OSError, ValueError, TypeError, ProbeFailure, http.client.HTTPException):
        print(ERROR)
        return 1
    print("PASS: dedicated dev edge authenticated one disposable binding; invalid JSON rejected.")
    print("PASS: wrong token, wrong trusted certificate, untrusted and missing certs denied.")
    print("PASS: ordinary development Go health remains available.")
    print("Not a delivery or activation receipt. Complete isolated signed delivery acceptance.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
