import hashlib
import hmac
import http.client
import json
import os
import stat
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from scripts import staging_webhook_fixture as fixture
from scripts import staging_webhook_receiver as receiver

DEST = "049ebd8e-fd01-4558-af16-ebd16f3f74ae"
EVENT_ID = "27aaab47-129c-4e15-8bb9-1450e61b7e62"
RUN = "1a2b3c4d5e1a2b3c4d5e1a2b"
SECRET = "synthetic-fixture-signing-secret"


class ReceiverTests(unittest.TestCase):
    def test_binding_mount_preserves_group_traversal_under_operator_umask(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(fixture.os, "chown") as own:
            previous = os.umask(0o077)
            try:
                config, journal = fixture.prepare_mounts(Path(directory))
            finally:
                os.umask(previous)
            own.assert_any_call(config, 0, fixture.UID)
            own.assert_any_call(journal, fixture.UID, fixture.UID)
            self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o750)
            self.assertEqual(stat.S_IMODE(journal.stat().st_mode), 0o700)

    def test_own_exact_staging_path_only(self):
        http = json.loads(fixture.route_config(RUN, {"certResolver": "fixture"}))["http"]
        self.assertEqual(set(http["routers"]), {fixture.FIXTURE})
        self.assertEqual(http["routers"][fixture.FIXTURE]["rule"],
                         f"Host(`api-dev.hookstride.com`) && Path(`/_hookstride_fixture/{RUN}`)")
        self.assertEqual(http["routers"][fixture.FIXTURE]["entryPoints"], ["https"])

    def test_signed_delivery_is_durably_recorded_before_ack(self):
        body = json.dumps({
            "id": EVENT_ID, "type": receiver.EVENT, "data": {"run": RUN, "sequence": 0},
        }).encode()
        now = int(time.time())
        stamp = str(now)
        sig = hmac.new(SECRET.encode(), stamp.encode() + b"." + body, hashlib.sha256)
        headers = {
            "Host": receiver.HOST, "X-Webhook-Timestamp": stamp, "X-Webhook-Id": EVENT_ID,
            "X-Webhook-Destination": DEST, "X-Webhook-Event": receiver.EVENT,
            "X-Webhook-Signature": "v1=" + sig.hexdigest(),
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config, journal = root / "binding", root / "journal"
            config.write_text(json.dumps({
                "destination": DEST, "secret": SECRET, "run": RUN, "expires": now + 200,
            }))
            with (
                patch.object(receiver, "CONFIG", config),
                patch.object(receiver, "JOURNAL", journal),
                receiver.Server(("127.0.0.1", 0), receiver.Handler) as server,
            ):
                server.fixture_path = "/_hookstride_fixture/" + RUN
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()

                def send(raw, values):
                    conn = http.client.HTTPConnection(*server.server_address, timeout=2)
                    with closing(conn) as client:
                        client.request("POST", server.fixture_path, raw, values)
                        return client.getresponse().status

                try:
                    self.assertEqual(send(body + b" ", headers), 403)
                    self.assertEqual(send(body, {**headers, "Host": "api.hookstride.com"}), 404)
                    wrong_dest = {**headers, "X-Webhook-Destination": EVENT_ID}
                    self.assertEqual(send(body, wrong_dest), 403)
                    self.assertFalse(journal.exists())
                    self.assertEqual(send(body, headers), 204)
                    self.assertEqual(json.loads(journal.read_text()), {
                        "id": EVENT_ID, "run": RUN, "sequence": 0,
                    })
                    self.assertEqual(send(body, headers), 204)
                    self.assertEqual(len(journal.read_text().splitlines()), 2)
                    config.write_text(json.dumps({
                        "destination": DEST, "secret": SECRET, "run": RUN, "expires": now - 1,
                    }))
                    self.assertEqual(send(body, headers), 403)
                finally:
                    server.shutdown()
                    worker.join(timeout=2)
