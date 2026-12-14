"""Real slow-header receiver tests; separate processes preserve pool patching."""
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        try:
            if self.path == "/fast":
                self.connection.sendall(b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n")
                return
            self.connection.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
            for _ in range(120):
                self.connection.sendall(b"x")
                time.sleep(.05)
            self.connection.sendall(b"\r\nContent-Length: 0\r\n\r\n")
        except OSError:
            pass

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True


class NotificationTransportTests(unittest.TestCase):
    def test_slow_headers_and_concurrent_recovery_in_both_pools(self):
        server = Server(("127.0.0.1", 0), Receiver)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            origin = f"http://127.0.0.1:{server.server_port}"
            for pool in ("sync", "gevent"):
                with self.subTest(pool=pool):
                    script = r"""
import sys
pool, origin = sys.argv[1:]
if pool == "gevent":
    from gevent import monkey
    monkey.patch_all()
from apps.alerts.transport import post_notification
import time
def send(path):
    return post_notification(origin + path, body=b"{}", headers={}, proxy=None, deadline=1.5)
assert send("/fast") == 204
start = time.monotonic()
try:
    send("/slow")
except RuntimeError:
    assert time.monotonic() - start < 3.5
else:
    raise AssertionError("slow response unexpectedly completed")
assert send("/fast") == 204
if pool == "gevent":
    import gevent
    def slow():
        try:
            send("/slow")
        except RuntimeError:
            return True
        return False
    start = time.monotonic()
    jobs = [gevent.spawn(slow) for _ in range(40)]
    gevent.joinall(jobs, timeout=5)
    assert all(job.ready() and job.successful() and job.value is True for job in jobs)
    assert time.monotonic() - start < 5
else:
    import asyncio
    from apps.alerts.transport import _async_post
    async def slow():
        try:
            await _async_post(origin + "/slow", body=b"{}", headers={}, proxy=None, deadline=1.5)
        except TimeoutError:
            return True
        return False
    async def run():
        assert all(await asyncio.gather(*(slow() for _ in range(40))))
    start = time.monotonic()
    asyncio.run(run())
    assert time.monotonic() - start < 5
assert send("/fast") == 204
"""
                    result = subprocess.run([sys.executable, "-c", script, pool, origin],
                                            capture_output=True, text=True, timeout=20)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        finally:
            server.shutdown()
            server.server_close()
