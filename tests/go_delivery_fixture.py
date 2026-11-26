import ssl
import subprocess
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ops.reliability.receiver import handler_factory

RECEIVER_HOST = "test-receiver.example.com"


@contextmanager
def signed_receiver_proxy(tmp_path, signing_secret):
    """Terminate one fixed CONNECT target at a fixture TLS receiver on loopback."""
    cert_path = tmp_path / "receiver.pem"
    key_path = tmp_path / "receiver.key"
    receipt_db = tmp_path / "receipts.sqlite3"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", f"/CN={RECEIVER_HOST}", "-addext", f"subjectAltName=DNS:{RECEIVER_HOST}",
            "-keyout", str(key_path), "-out", str(cert_path),
        ],
        check=True,
        capture_output=True,
        timeout=10,
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert_path, key_path)
    receiver = handler_factory(signing_secret, "fixture-only-receipt-token", receipt_db)

    class ReceiverProxy(BaseHTTPRequestHandler):
        def do_CONNECT(self):
            if self.path != f"{RECEIVER_HOST}:443":
                self.send_error(403)
                return
            self.send_response_only(200, "Connection established")
            self.end_headers()
            self.wfile.flush()
            self.connection.settimeout(5)
            with tls.wrap_socket(self.connection, server_side=True) as connection:
                receiver(connection, self.client_address, self.server)

    with ThreadingHTTPServer(("127.0.0.1", 0), ReceiverProxy) as proxy:
        thread = threading.Thread(target=proxy.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{proxy.server_port}", cert_path, receipt_db
        finally:
            proxy.shutdown()
            thread.join()
