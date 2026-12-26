"""Fixed, credential-free maintenance responder for the reviewed fresh route.

No body is read or logged. It has no database, payment or application access.
This is not installed, started, or routed in production by this source draft.
"""
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import BoundedSemaphore

RETRY_AFTER = "30"
BODY = b'{"code":"MAINTENANCE","detail":"Retry the request later."}\n'


class MaintenanceHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Hookstride-Maintenance"
    sys_version = ""

    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_message(self, *_):
        # Paths/Authorization/headers can contain credentials. No request log.
        pass

    def handle_expect_100(self):
        self._unavailable()
        return False

    def _unavailable(self):
        self.close_connection = True
        self.send_response(503)
        self.send_header("Retry-After", RETRY_AFTER)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(BODY)))
        self.send_header("Connection","close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(BODY)

    def __getattr__(self, name):
        # Every HTTP method, including provider-specific methods, is fenced.
        if name.startswith("do_"):
            return self._unavailable
        raise AttributeError(name)


class MaintenanceServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, address):
        super().__init__(address, MaintenanceHandler)
        self.slots = BoundedSemaphore(32)

    def process_request(self, request, client_address):
        # A saturated process must not accept a request or buffer its body.
        if not self.slots.acquire(blocking=False):
            with suppress(OSError):
                request.settimeout(0.1)
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Retry-After: 30\r\nCache-Control: no-store\r\n"
                    b"Content-Length: 0\r\nConnection: close\r\n\r\n")
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # An untrusted/disconnected request must never log user data.
        pass


if __name__ == "__main__":
    # Only the reviewed immutable candidate's private maintenance container
    # may invoke this. No published host port or access to app/DB credentials.
    with MaintenanceServer(("0.0.0.0",8080)) as server:
        server.serve_forever()
