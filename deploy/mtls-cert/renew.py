"""Coolify DNS-01 renewal for the dedicated development listener only."""
import os
import ssl
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509

HOST = "mtls-dev.hookstride.com"
LIVE = Path("/etc/letsencrypt/live") / HOST
EXPORT = Path("/export")
AUTH = Path("/run/dns/cloudflare.ini")


def publish(name, content):
    with tempfile.NamedTemporaryFile(dir=EXPORT, delete=False) as output:
        output.write(content)
        output.flush()
        os.fchmod(output.fileno(), 0o400)
        os.fchown(output.fileno(), 65532, 65532)
    os.replace(output.name, EXPORT / name)


def validate(cert, key):
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert, key)
    leaf = x509.load_pem_x509_certificate(cert.read_bytes())
    names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    now = datetime.now(UTC)
    if (names.get_values_for_type(x509.DNSName) != [HOST]
            or leaf.not_valid_before_utc > now
            or leaf.not_valid_after_utc <= now + timedelta(days=7)):
        raise ValueError("Unexpected server certificate identity or lifetime")


def renew():
    subprocess.run([
        "certbot", "certonly", "--non-interactive", "--agree-tos",
        "--email", os.environ["ACME_EMAIL"], "--cert-name", HOST, "-d", HOST,
        "--dns-cloudflare", "--dns-cloudflare-credentials", str(AUTH),
        "--dns-cloudflare-propagation-seconds", "90", "--key-type", "ecdsa",
        "--keep-until-expiring",
    ], check=True)
    cert, key = LIVE / "fullchain.pem", LIVE / "privkey.pem"
    validate(cert, key)
    publish("server.key", key.read_bytes())
    publish("server.crt", cert.read_bytes())


if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        validate(EXPORT / "server.crt", EXPORT / "server.key")
        sys.exit(0)
    os.umask(0o077)
    token = os.environ.pop("CF_DNS_API_TOKEN").strip()
    if not token or len(token.splitlines()) != 1:
        sys.exit("Invalid DNS token format")
    AUTH.write_text("dns_cloudflare_api_token = " + token + "\n")
    del token
    while True:
        try:
            renew()
            print("Dedicated mTLS server certificate exported.")
        except (OSError, ValueError, x509.ExtensionNotFound, subprocess.CalledProcessError):
            print("Certificate issuance or export failed. Check DNS credentials and ACME status.")
            time.sleep(3600)
        else:
            time.sleep(43200)
