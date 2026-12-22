"""Non-event commissioning check of the dedicated development mTLS edge.

This verifies the listener and an exact disposable binding, not delivery or
global readiness. It deliberately sends invalid JSON; no event can be accepted.
No proxy environment variables, redirects, customer keys or response body logs.
"""

import argparse
import http.client
import json
import re
import secrets
import ssl
import stat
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


def call(ctx, token):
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
        return response.status, json.loads(body)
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


def verify(token, correct, trusted_wrong, untrusted, missing):
    if not re.fullmatch(r"whmtls_[a-f0-9]{64}", token):
        raise ProbeFailure(ERROR)
    wrong_token = "whmtls_" + secrets.token_hex(32)
    if wrong_token == token or call(correct, token) != (400, {"detail": PARSE_ERROR}):
        raise ProbeFailure(ERROR)
    if call(correct, wrong_token) != (401, {"detail": "invalid API key"}):
        raise ProbeFailure(ERROR)
    if call(trusted_wrong, token) != (401, {"detail": "invalid API key"}):
        raise ProbeFailure(ERROR)
    # Use only the invalid token when challenging the TLS gate itself.
    require_tls_denial(untrusted, wrong_token)
    require_tls_denial(missing, wrong_token)
    ordinary_health()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable-dev", action="store_true", required=True)
    parser.add_argument("--token-file", required=True)
    for name in ("correct", "trusted-wrong", "untrusted"):
        parser.add_argument(f"--{name}-cert", required=True)
        parser.add_argument(f"--{name}-key", required=True)
    args = parser.parse_args(argv)
    try:
        token = Path(private_file(args.token_file)).read_text(encoding="ascii").strip()
        verify(
            token,
            context(args.correct_cert, args.correct_key),
            context(args.trusted_wrong_cert, args.trusted_wrong_key),
            context(args.untrusted_cert, args.untrusted_key),
            context(),
        )
    except (OSError, ValueError, ProbeFailure, http.client.HTTPException):
        print(ERROR)
        return 1
    print("PASS: dedicated dev edge authenticated one disposable binding; invalid JSON rejected.")
    print("PASS: wrong token, wrong trusted certificate, untrusted and missing certificates denied.")
    print("PASS: ordinary development Go health remains available.")
    print("This is not a delivery or activation receipt. Complete isolated signed delivery acceptance.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
