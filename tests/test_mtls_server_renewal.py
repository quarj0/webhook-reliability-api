import runpy
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519


def test_dedicated_server_certificate_checks(tmp_path):
    script = Path(__file__).resolve().parents[1] / "deploy/mtls-cert/renew.py"
    validate = runpy.run_path(str(script))["validate"]
    cert, key = tmp_path / "server.crt", tmp_path / "server.key"
    now = datetime.now(UTC)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "fixture")])
    signer = ed25519.Ed25519PrivateKey.generate()

    def write(host, days):
        leaf = (
            x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(signer.public_key()).serial_number(1)
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
            .sign(signer, None)
        )
        cert.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))

    def store(private):
        key.write_bytes(private.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))

    store(signer)
    write("mtls-dev.hookstride.com", 30)
    validate(cert, key)
    for host, days in (("mtls.hookstride.com", 30), ("mtls-dev.hookstride.com", 1)):
        write(host, days)
        with pytest.raises(ValueError):
            validate(cert, key)
    store(ed25519.Ed25519PrivateKey.generate())
    with pytest.raises(ssl.SSLError):
        validate(cert, key)
