#!/usr/bin/env python3
"""Bounded receiver for a single signed staging fixture. Never stores request bodies."""

import hashlib
import hmac
import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HOST = "api-dev.hookstride.com"
EVENT = "fixture.cutover"
CONFIG = Path("/fixture/config/binding.json")
JOURNAL = Path("/fixture/journal/receipts.jsonl")
MAX_BODY = 8192
MAX_SEQUENCE = 512
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
RUN = re.compile(r"[a-f0-9]{24}")


def receipt(headers, body, settings, now):
    stamp = headers.get("X-Webhook-Timestamp", "")
    signature = headers.get("X-Webhook-Signature", "")
    if (
        len(body) > MAX_BODY
        or now >= settings["expires"]
        or not re.fullmatch(r"[0-9]{1,11}", stamp)
        or abs(now - int(stamp)) > 300
        or headers.get("X-Webhook-Destination") != settings["destination"]
        or headers.get("X-Webhook-Event") != EVENT
        or not re.fullmatch(r"v1=[0-9a-f]{64}", signature)
    ):
        raise ValueError("invalid fixture request")
    mac = hmac.new(settings["secret"].encode(), stamp.encode() + b"." + body, hashlib.sha256)
    if not hmac.compare_digest(signature, "v1=" + mac.hexdigest()):
        raise ValueError("invalid signature")
    envelope = json.loads(body)
    if not isinstance(envelope, dict):
        raise ValueError("invalid envelope")
    event_id = envelope.get("id")
    data = envelope.get("data")
    if (
        not isinstance(event_id, str)
        or not UUID.fullmatch(event_id)
        or headers.get("X-Webhook-Id") != event_id
        or envelope.get("type") != EVENT
        or not isinstance(data, dict)
        or data.get("run") != settings["run"]
        or type(data.get("sequence")) is not int
        or not 0 <= data["sequence"] < MAX_SEQUENCE
    ):
        raise ValueError("invalid fixture envelope")
    return {"id": event_id, "run": settings["run"], "sequence": data["sequence"]}


def append_record(path, record):
    line = json.dumps(record, separators=(",", ":")) + "\n"
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as out:
        if os.fstat(out.fileno()).st_size + len(line) > 1_000_000:
            raise OSError("fixture journal reached capacity")
        out.write(line)
        out.flush()
        os.fsync(out.fileno())
    directory = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(2)

    def log_message(self, *_args):
        pass

    def respond(self, code):
        self.send_response_only(code)
        self.send_header("Cache-Control", "no-store")
        if code != 204:
            self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def allowed_route(self):
        return self.path == self.server.fixture_path and self.headers.get("Host") == HOST

    def do_HEAD(self):
        self.respond(204 if self.allowed_route() else 404)

    def do_POST(self):
        if not self.allowed_route():
            return self.respond(404)
        if (
            self.headers.get("Transfer-Encoding")
            or len(self.headers.get_all("Content-Length", [])) != 1
            or not re.fullmatch(r"[0-9]{1,5}", self.headers["Content-Length"])
        ):
            return self.respond(400)
        length = int(self.headers["Content-Length"])
        if not 0 < length <= MAX_BODY:
            return self.respond(413)
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                return self.respond(400)
            settings = json.loads(CONFIG.read_text())
            record = receipt(self.headers, raw, settings, time.time())
        except FileNotFoundError:
            return self.respond(503)
        except (ValueError, KeyError, TypeError):
            return self.respond(403)
        except OSError:
            return self.respond(503)
        try:
            append_record(JOURNAL, record)
        except OSError:
            return self.respond(503)
        return self.respond(204)


class Server(HTTPServer):
    def handle_error(self, *_args):
        # Never emit message text, payloads or header values to the container log.
        pass


def main():
    run = os.environ.get("HOOKSTRIDE_FIXTURE_RUN", "")
    if not RUN.fullmatch(run):
        raise SystemExit("A staging fixture run ID is required.")
    server = Server(("0.0.0.0", 8000), Handler)
    server.fixture_path = "/_hookstride_fixture/" + run
    server.serve_forever()


if __name__ == "__main__":
    main()
