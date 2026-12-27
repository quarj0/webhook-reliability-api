"""Non-event commissioning check of the dedicated development mTLS edge.

This verifies the listener and an exact disposable binding, not delivery or
global readiness. It deliberately sends invalid JSON; no event can be accepted.
No proxy environment variables, redirects, customer keys or response body logs.
"""

import argparse
import base64
import http.client
import json
import os
import re
import secrets
import ssl
import stat
import tempfile
import time
from pathlib import Path

HOST = "mtls-dev.hookstride.com"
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


def call(ctx, token, *, witness=False):
    # Direct HTTPSConnection avoids environment-defined proxies or redirects.
    conn = http.client.HTTPSConnection(HOST, 443, context=ctx, timeout=8)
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
    conn = http.client.HTTPSConnection("api-dev.hookstride.com", 443, timeout=8)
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


def require_tls_denial(ctx, invalid):
    try:
        call(ctx, invalid)
    except ssl.SSLError as exc:
        # A name mismatch, unreachable service, or untrusted server is not
        # proof that the intended listener rejected a client certificate.
        if not isinstance(exc, ssl.SSLCertVerificationError) and exc.reason in DENIALS:
            return
        raise ProbeFailure(ERROR) from None
    raise ProbeFailure(ERROR)


def verify(token, correct, trusted_wrong, untrusted, missing, *, attest=False):
    if not re.fullmatch(r"whmtls_[a-f0-9]{64}", token):
        raise ProbeFailure(ERROR)
    wrong_token = "whmtls_" + secrets.token_hex(32)
    positive = call(correct, token, witness=True) if attest else call(correct, token)
    if (
        wrong_token == token or positive[:2] != (400, {"detail": PARSE_ERROR})
        or attest and (len(positive) != 3 or not isinstance(positive[2], str)
                       or not re.fullmatch(r"[a-f0-9]{64}", positive[2]))
    ):
        raise ProbeFailure(ERROR)
    if call(correct, wrong_token) != (401, {"detail": "invalid API key"}):
        raise ProbeFailure(ERROR)
    if call(trusted_wrong, token) != (401, {"detail": "invalid API key"}):
        raise ProbeFailure(ERROR)
    # Use only the invalid token when challenging the TLS gate itself.
    require_tls_denial(untrusted, wrong_token)
    require_tls_denial(missing, wrong_token)
    ordinary_health()
    return positive[2] if attest else None


def _b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def write_attestation(instance, key_path, output_path):
    """Write a bounded public edge lease *only after* the actual TLS probe.

    The operator signing key stays in a private file, never a public mount.
    The signed lease contains no client identity, token or customer data.
    """
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    if not isinstance(instance, str) or not re.fullmatch(r"[a-f0-9]{64}", instance):
        raise ProbeFailure(ERROR)
    key = load_pem_private_key(Path(private_file(key_path)).read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ProbeFailure(ERROR)
    now = int(time.time())
    payload = json.dumps({
        "checked_at": now, "expires_at": now + 120, "host": HOST,
        "instance": instance, "version": "hookstride.mtls-edge.v1",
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
    for name in ("correct", "trusted-wrong", "untrusted"):
        parser.add_argument(f"--{name}-cert", required=True)
        parser.add_argument(f"--{name}-key", required=True)
    args = parser.parse_args(argv)
    if bool(args.attestation_key_file) != bool(args.attestation_output):
        parser.error("attestation key and public output must be supplied together")
    try:
        token = Path(private_file(args.token_file)).read_text(encoding="ascii").strip()
        instance = verify(
            token,
            context(args.correct_cert, args.correct_key),
            context(args.trusted_wrong_cert, args.trusted_wrong_key),
            context(args.untrusted_cert, args.untrusted_key),
            context(),
            attest=bool(args.attestation_key_file),
        )
        if args.attestation_key_file:
            write_attestation(instance, args.attestation_key_file, args.attestation_output)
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
