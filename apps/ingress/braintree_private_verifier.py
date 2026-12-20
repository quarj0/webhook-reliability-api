"""Private, single-source Braintree sandbox verifier over a Unix socket.

Not mounted in Django and never binds TCP. This process neither accepts
webhooks nor performs payments. Its caller must validate Go authority and
durably accept provider events before acknowledging their public delivery.
"""
import hmac
import json
import os
import re
import signal
import socketserver
import stat
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qsl
from uuid import UUID

from .braintree_sandbox_sdk import (
    MAX_FORM_BYTES,
    BraintreeSandboxRejected,
    SandboxCredentials,
    sandbox_gateway,
    verify_sandbox_notification,
)

_TOKEN = re.compile(r"[0-9a-f]{64}")
_CHALLENGE = re.compile(r"[0-9a-f]{20,32}")


def canonical_id(value):
    if len(value) != 36 or str(UUID(value)) != value or UUID(value).int == 0:
        raise ValueError("Invalid sandbox scope.")
    return value


@dataclass(frozen=True)
class Scope:
    workspace: str
    project: str
    source: str
    activation: str

    def __post_init__(self):
        for value in (self.workspace, self.project, self.source, self.activation):
            canonical_id(value)


@dataclass(frozen=True)
class Verifier:
    scope: Scope
    token: str = field(repr=False)
    credentials: SandboxCredentials = field(repr=False)

    def __post_init__(self):
        if not _TOKEN.fullmatch(self.token):
            raise ValueError("Set a dedicated random 32-byte verifier token in hex.")

    def authorized(self, headers):
        token = headers.get_all("Authorization", [])
        if len(token) != 1 or not re.fullmatch(r"Bearer [0-9a-f]{64}", token[0]):
            return False
        if not hmac.compare_digest(token[0][7:], self.token):
            return False
        return all(
            headers.get_all("X-Hookstride-" + name, []) == [value]
            for name, value in (
                ("Workspace", self.scope.workspace),
                ("Project", self.scope.project),
                ("Source", self.scope.source),
                ("Activation", self.scope.activation),
            )
        )

    def verify(self, operation, body):
        if operation == "/verify":
            result = verify_sandbox_notification(body, self.credentials)
            return {
                "kind": result.event_type,
                "occurred_at": result.event_time.isoformat(),
                "receipt_key": result.receipt_key,
            }
        if len(body) > 128:
            raise BraintreeSandboxRejected("Invalid sandbox challenge.")
        try:
            fields = parse_qsl(body.decode("ascii"), strict_parsing=True, max_num_fields=1)
            [[name, challenge]] = fields
            if name != "bt_challenge" or not _CHALLENGE.fullmatch(challenge):
                raise ValueError
            response = sandbox_gateway(self.credentials).webhook_notification.verify(challenge)
            if not isinstance(response, str) or not 0 < len(response) <= 512:
                raise ValueError
        except (UnicodeError, ValueError, TypeError):
            raise BraintreeSandboxRejected("Invalid sandbox challenge.") from None
        return {"challenge_response": response}


class PrivateHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(1.0)
        super().setup()

    def log_message(self, *args):
        # No request URL, tenant IDs, credentials or callback data in logs.
        return

    def respond(self, status, body=None):
        data = b"" if body is None else json.dumps(body).encode("ascii")
        self.send_response_only(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_POST(self):
        verifier = self.server.verifier
        if self.path not in {"/verify", "/challenge"} or not verifier.authorized(self.headers):
            self.respond(404)
            return
        if self.headers.get_all("Content-Type", []) != ["application/x-www-form-urlencoded"]:
            self.respond(415)
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (
            "Transfer-Encoding" in self.headers
            or len(lengths) != 1
            or not re.fullmatch(r"[1-9][0-9]{0,6}", lengths[0])
        ):
            self.respond(400)
            return
        count = int(lengths[0])
        if count > (128 if self.path == "/challenge" else MAX_FORM_BYTES):
            self.respond(413)
            return
        try:
            body = self.rfile.read(count)
        except TimeoutError:
            self.respond(408)
            return
        if len(body) != count:
            self.respond(400)
            return
        try:
            result = verifier.verify(self.path, body)
        except BraintreeSandboxRejected:
            self.respond(401)
            return
        except Exception:
            self.respond(503)
            return
        self.respond(200, result)

    def do_GET(self):
        self.respond(404)


class PrivateVerifierServer(socketserver.UnixStreamServer):
    request_queue_size = 8

    def __init__(self, socket_path, verifier):
        if not os.path.isabs(socket_path):
            raise ValueError("The private verifier socket must use an absolute path.")
        parent = os.stat(os.path.dirname(socket_path))
        if not stat.S_ISDIR(parent.st_mode) or parent.st_mode & 0o007:
            raise ValueError("Use a private, non-world-accessible socket directory.")
        self.verifier = verifier
        old_umask = os.umask(0o117)
        try:
            super().__init__(socket_path, PrivateHandler)
        finally:
            os.umask(old_umask)

    def handle_error(self, request, client_address):
        # A disconnected or timed-out caller should not log callback internals.
        return


def private_secret(environ, name):
    value, path = environ.get(name, ""), environ.get(name + "_FILE", "")
    if path:
        if value or not os.path.isabs(path):
            raise ValueError("Set exactly one sandbox secret source.")
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError
                raw = stream.read(257)
            if len(raw) > 256:
                raise ValueError
            value = raw.decode("ascii").strip()
        except (OSError, UnicodeError, ValueError):
            raise ValueError("Sandbox secret could not be loaded.") from None
    if not value or len(value) > 256:
        raise ValueError("Sandbox secret could not be loaded.")
    return value


def _shutdown(_signal, _frame):
    raise SystemExit(0)


def main():
    if os.environ.get("HOOKSTRIDE_BRAINTREE_PRIVATE_MODE") != "sandbox-only":
        raise SystemExit("Private Braintree sandbox verifier is disabled.")
    env = os.environ
    scope = Scope(*(env["HOOKSTRIDE_BRAINTREE_" + name] for name in (
        "WORKSPACE_ID", "PROJECT_ID", "SOURCE_ID", "ACTIVATION_ID",
    )))
    names = ("MERCHANT_ID", "PUBLIC_KEY", "PRIVATE_KEY")
    credentials = SandboxCredentials(*(
        private_secret(env, "BRAINTREE_SANDBOX_" + name) for name in names
    ))
    # Check dependency and credential shape before binding the socket.
    sandbox_gateway(credentials)
    token = private_secret(env, "HOOKSTRIDE_BRAINTREE_PRIVATE_TOKEN")
    signal.signal(signal.SIGTERM, _shutdown)
    with PrivateVerifierServer(
        env["HOOKSTRIDE_BRAINTREE_PRIVATE_SOCKET"],
        Verifier(scope, token, credentials),
    ) as server:
        try:
            server.serve_forever()
        finally:
            os.unlink(server.server_address)


if __name__ == "__main__":
    main()
