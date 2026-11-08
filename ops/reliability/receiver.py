#!/usr/bin/env python3
"""Dedicated staging-only signed receiver for external synthetic delivery tests.

Host this outside the Hookstride backend host. Never attach real customer
destinations or production signing secrets. Use TLS termination at your proxy.
"""

import argparse
import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

MAX_BODY = 16384
PROBE_EVENT = "hookstride.synthetic.delivery"
RECEIPT_RE = re.compile(r"^/receipts/([0-9a-f]{32})$")


def verify(secret, headers, body, *, now=None):
    now = int(now if now is not None else time.time())
    if len(body) > MAX_BODY:
        return None
    stamp = headers.get("X-Webhook-Timestamp", "")
    sig = headers.get("X-Webhook-Signature", "")
    if not stamp.isascii() or not stamp.isdecimal() or len(stamp) > 12:
        return None
    timestamp = int(stamp)
    if abs(now - timestamp) > 300:
        return None
    expected = "v1=" + hmac.new(
        secret.encode("utf-8"), stamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return None
    try:
        event = json.loads(body)
        event_id = str(uuid.UUID(event["id"]))
        event_type = event["type"]
        data = event["data"]
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    if (
        event_type != PROBE_EVENT or not isinstance(data, dict)
        or not isinstance(data.get("probe_id"), str)
        or not re.fullmatch(r"[0-9a-f]{32}", data["probe_id"])
        or headers.get("X-Webhook-Id", "") != event_id
        or headers.get("X-Webhook-Event", "") != event_type
    ):
        return None
    return data["probe_id"], event_id


def init_db(conn):
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS receipts ("
        "probe_id TEXT PRIMARY KEY, event_id TEXT NOT NULL, received_at INTEGER NOT NULL)"
    )


def handler_factory(secret, read_token, db_path):
    class Receiver(BaseHTTPRequestHandler):
        server_version = "Hookstride-Synthetic-Receiver"
        sys_version = ""

        def log_message(self, format, *args):
            # No body, signatures, authorization headers or probe IDs in logs.
            pass

        def send_json(self, code, data):
            body = json.dumps(data, separators=(",", ":")).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if urlsplit(self.path).path != "/hookstride":
                return self.send_json(404, {"error": "not_found"})
            raw_size = self.headers.get("Content-Length", "")
            if not raw_size.isdecimal() or int(raw_size) > MAX_BODY:
                return self.send_json(413, {"error": "invalid_size"})
            body = self.rfile.read(int(raw_size))
            receipt = verify(secret, self.headers, body)
            if receipt is None:
                return self.send_json(401, {"error": "invalid_signature"})
            probe_id, event_id = receipt
            with sqlite3.connect(db_path, timeout=10) as db:
                init_db(db)
                db.execute(
                    "INSERT OR IGNORE INTO receipts(probe_id, event_id, received_at) "
                    "VALUES (?, ?, ?)", (probe_id, event_id, int(time.time()))
                )
                db.commit()
            self.send_json(200, {"received": True})

        def do_GET(self):
            match = RECEIPT_RE.fullmatch(urlsplit(self.path).path)
            if not match:
                return self.send_json(404, {"error": "not_found"})
            authorization = self.headers.get("Authorization", "")
            if not hmac.compare_digest(authorization, "Bearer " + read_token):
                return self.send_json(401, {"error": "unauthorized"})
            with sqlite3.connect(db_path, timeout=10) as db:
                init_db(db)
                row = db.execute(
                    "SELECT event_id FROM receipts WHERE probe_id=?",
                    (match.group(1),),
                ).fetchone()
            if row is None:
                return self.send_json(404, {"received": False})
            self.send_json(200, {"received": True, "event_id": row[0]})

    return Receiver


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", required=True)
    p.add_argument("--bind", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    args = p.parse_args()
    secret = os.getenv("HOOKSTRIDE_TEST_DESTINATION_SECRET", "")
    token = os.getenv("HOOKSTRIDE_TEST_RECEIPT_TOKEN", "")
    if len(secret) < 32 or len(token) < 32 or secret == token:
        p.error("Set two different, random, 32+ character test-only secrets.")
    if args.bind not in ("127.0.0.1", "::1"):
        p.error("Bind to loopback and terminate HTTPS in a trusted reverse proxy.")
    with sqlite3.connect(args.db, timeout=10) as db:
        init_db(db)
    server = ThreadingHTTPServer(
        (args.bind, args.port), handler_factory(secret, token, args.db)
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
