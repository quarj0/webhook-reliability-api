"""Disposable actual Django HTTPS + installed CLI wheel browser authorization."""

import ipaddress
import json
import os
import queue
import re
import ssl
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from django.core.handlers.wsgi import WSGIHandler
from django.core.servers.basehttp import ThreadedWSGIServer
from django.test import TransactionTestCase, override_settings
from django.test.testcases import QuietWSGIRequestHandler

from apps.controlplane.models import CLI_DEVICE_TOKEN_PURPOSE, ControlToken
from tests.test_cli_device_authorization import BASE, DeviceFixture

# The wheel's actual CLI entrypoint runs. Only this test process substitutes a
# loopback API origin and independently trusted local certificate. Production
# constants, canonical origin selection and no-proxy policy are not modified.
WHEEL_ENTRYPOINT = """
import ssl, sys
from importlib.metadata import version
import httpx
from hookstride_cli import device_auth, main
assert version("hookstride-cli") == "1.3.0"
assert "site-packages" in device_auth.__file__
origin, cafile = sys.argv[1:3]
main.ORIGINS["dev"] = origin
device_auth.ORIGINS["dev"] = origin
original = httpx.Client
def fixture_client(*args, **kwargs):
    if kwargs.get("base_url") != origin:
        raise RuntimeError("Unexpected non-fixture API origin")
    kwargs["verify"] = ssl.create_default_context(cafile=cafile)
    kwargs["trust_env"] = False
    return original(*args, **kwargs)
httpx.Client = fixture_client
sys.argv = ["hookstride", "--env", "dev", *sys.argv[3:]]
main.app()
"""


def _certificate(directory):
    now = datetime.now(UTC)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Fixture CA")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=None,
                decipher_only=None,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")]))
        .issuer_name(ca_name)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=None,
                decipher_only=None,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )
    cafile, certfile, keyfile = (directory / name for name in ("ca.pem", "leaf.pem", "key.pem"))
    cafile.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    certfile.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(
        leaf_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    keyfile.chmod(0o600)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(certfile, keyfile)
    return cafile, context


@override_settings(
    HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride-dev.quarjoba.workers.dev",
    ALLOWED_HOSTS=["127.0.0.1"],
    SECURE_SSL_REDIRECT=False,
)
class InstalledCLIWireTests(DeviceFixture, TransactionTestCase):
    def test_installed_wheel_device_flow_against_real_django_tls(self):
        executable = os.environ.get("HOOKSTRIDE_TEST_DEVICE_WHEEL_PYTHON")
        if not executable:
            self.skipTest("Dedicated installed-wheel fixture supplies its Python executable.")
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            cafile, context = _certificate(directory)
            server = ThreadedWSGIServer(
                ("127.0.0.1", 0),
                QuietWSGIRequestHandler,
                allow_reuse_address=False,
            )
            server.set_app(WSGIHandler())
            server.socket = context.wrap_socket(server.socket, server_side=True)
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            origin = f"https://127.0.0.1:{server.server_address[1]}"
            env = {
                key: value
                for key, value in os.environ.items()
                if key not in {"PYTHONPATH", "PYTHONHOME"} and not key.startswith("HOOKSTRIDE_")
            }
            env.update(
                {
                    "HOME": temporary,
                    "PYTHONNOUSERSITE": "1",
                    "PYTHONUNBUFFERED": "1",
                    "HOOKSTRIDE_CONFIG_FILE": str(directory / "settings.json"),
                }
            )
            command = [executable, "-c", WHEEL_ENTRYPOINT, origin, str(cafile)]
            process = None
            try:
                with httpx.Client(
                    base_url=origin,
                    verify=ssl.create_default_context(cafile=str(cafile)),
                    follow_redirects=False,
                    trust_env=False,
                ) as probe:
                    self.assertEqual(probe.get(BASE + "start/").status_code, 405)
                process = subprocess.Popen(
                    [*command, "auth", "login", "--no-browser"],
                    cwd=temporary,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                lines = queue.Queue()

                def read_output():
                    for line in process.stdout:
                        lines.put(line)

                reader = Thread(target=read_output, daemon=True)
                reader.start()
                captured = []
                code = None
                while not code:
                    try:
                        line = lines.get(timeout=10)
                    except queue.Empty:
                        self.fail(
                            f"CLI fixture stopped before code; exit={process.poll()} "
                            f"output={''.join(captured)[-1000:]}"
                        )
                    captured.append(line)
                    match = re.search(r"Enter code: ([A-Z2-9]{4}-[A-Z2-9]{4})", line)
                    if match:
                        code = match.group(1)
                with httpx.Client(
                    base_url=origin,
                    verify=ssl.create_default_context(cafile=str(cafile)),
                    follow_redirects=False,
                    trust_env=False,
                    headers={"Authorization": f"Bearer {self.browser_raw}"},
                ) as browser:
                    inspected = browser.post(BASE + "inspect/", json={"user_code": code})
                    self.assertEqual(inspected.status_code, 200)
                    self.assertNotIn("token", inspected.json())
                    decided = browser.post(
                        BASE + "decide/",
                        json={
                            "user_code": code,
                            "decision": "approve",
                            "workspace_id": str(self.own.pk),
                        },
                    )
                    self.assertEqual(decided.status_code, 204)
                self.assertEqual(process.wait(timeout=20), 0)
                reader.join(timeout=5)
                while not lines.empty():
                    captured.append(lines.get_nowait())
                self.assertIn("Authenticated.", "".join(captured))

                saved = directory / ".config" / "hookstride" / "cli-auth" / "dev.json"
                credential = json.loads(saved.read_text())
                self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
                self.assertEqual(credential["workspace_id"], str(self.own.pk))
                self.assertNotIn(credential["token"], "".join(captured))
                self.assertNotIn(self.browser_raw, "".join(captured))

                def invoke(*args):
                    return subprocess.run(
                        [*command, "--json", *args],
                        cwd=temporary,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )

                status = invoke("auth", "status")
                self.assertEqual(status.returncode, 0)
                self.assertTrue(json.loads(status.stdout)["authenticated"])
                projects = invoke("projects", "list")
                self.assertEqual(projects.returncode, 0)
                self.assertEqual(
                    [row["id"] for row in json.loads(projects.stdout)], [str(self.project.pk)]
                )
                forbidden = invoke("projects", "use", str(self.other_project.pk))
                self.assertNotEqual(forbidden.returncode, 0)
                logout = invoke("auth", "logout")
                self.assertEqual(logout.returncode, 0)
                self.assertTrue(json.loads(logout.stdout)["logged_out"])
                self.assertFalse(saved.exists())
                revoked = ControlToken.objects.get(purpose=CLI_DEVICE_TOKEN_PURPOSE)
                self.assertIsNotNone(revoked.revoked_at)
                for result in (status, projects, forbidden, logout):
                    self.assertNotIn(credential["token"], result.stdout + result.stderr)
            finally:
                if process is not None and process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                server.shutdown()
                server.server_close()
                worker.join(timeout=5)
