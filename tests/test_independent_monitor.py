"""Deterministic off-host monitor tests; no external calls or credentials."""

import hashlib
import hmac
import json
import sqlite3
import sys
import unittest
from datetime import UTC, datetime
from pathlib import Path

MODULES = Path(__file__).resolve().parents[1] / "ops" / "reliability"
sys.path.insert(0, str(MODULES))
import monitor  # noqa: E402
import receiver  # noqa: E402


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        monitor.init_store(self.db)
        self.now = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
        self.slot = int(self.now.timestamp()) // 300

    def tearDown(self):
        self.db.close()

    def sample(self, service, slot, result, reason="ok"):
        return monitor.record_check(
            self.db, service, slot,
            datetime.fromtimestamp(slot * 300, UTC), result, reason, "europe-west",
        )

    def test_confirmation_and_recovery_emit_incident_events_once(self):
        self.sample("api", self.slot - 4, "up")
        self.sample("api", self.slot - 3, "down", "http_status")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM incident_events").fetchone()[0], 0)
        self.sample("api", self.slot - 2, "down", "http_status")
        self.assertEqual(monitor.last_incident_state(self.db, "api")[1], "opened")
        self.sample("api", self.slot - 1, "up")
        self.assertEqual(monitor.last_incident_state(self.db, "api")[1], "opened")
        self.sample("api", self.slot, "up")
        self.assertEqual(monitor.last_incident_state(self.db, "api")[1], "resolved")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM incident_events").fetchone()[0], 2)
        report = monitor.summarize(self.db, now=self.now, days=1)
        self.assertEqual(len(report["incidents"]), 1)
        self.assertIsNotNone(report["incidents"][0]["resolved_at"])

    def test_duplicate_slot_cannot_rewrite_outage(self):
        self.assertTrue(self.sample("frontend", self.slot, "down"))
        self.assertFalse(self.sample("frontend", self.slot, "up"))
        got = self.db.execute(
            "SELECT result FROM checks WHERE name='frontend'"
        ).fetchone()[0]
        self.assertEqual(got, "down")

    def test_missing_and_unknown_are_not_counted_as_uptime(self):
        self.sample("api", self.slot, "up")
        report = monitor.summarize(self.db, now=self.now, days=1)
        self.assertIsNone(report["services"]["api"]["availability_percent"])
        self.assertEqual(report["services"]["api"]["missing_or_unknown"], 287)
        self.assertEqual(report["services"]["api"]["current"], "up")
        self.assertEqual(report["services"]["delivery"]["current"], "unknown")

    def test_complete_day_calculates_fraction_without_hiding_failure(self):
        for slot in range(self.slot - 287, self.slot + 1):
            self.sample("readiness", slot, "down" if slot == self.slot - 1 else "up")
        report = monitor.summarize(self.db, now=self.now, days=1)
        readiness = report["services"]["readiness"]
        self.assertEqual(readiness["coverage_percent"], 100)
        self.assertEqual(readiness["availability_percent"], round(287 / 288 * 100, 2))

    def test_future_and_stale_samples_do_not_report_current_health(self):
        self.sample("delivery", self.slot - 15, "up")
        self.sample("delivery", self.slot + 10, "up")
        report = monitor.summarize(self.db, now=self.now, days=1)
        self.assertEqual(report["services"]["delivery"]["current"], "unknown")

    def test_missing_sample_does_not_close_incident(self):
        self.sample("api", self.slot - 5, "down")
        self.sample("api", self.slot - 4, "down")
        self.sample("api", self.slot - 2, "up")
        self.sample("api", self.slot, "up")
        self.assertEqual(monitor.last_incident_state(self.db, "api")[1], "opened")

    def test_unresolved_outage_survives_more_than_forty_recent_incidents(self):
        self.sample("delivery", self.slot - 100, "down")
        self.sample("delivery", self.slot - 99, "down")
        unresolved = self.db.execute(
            "SELECT incident_id FROM incident_events "
            "WHERE service='delivery' AND action='opened'"
        ).fetchone()[0]
        for i in range(45):
            incident = f"closed-{i}"
            self.db.execute(
                "INSERT INTO incident_events("
                "incident_id, service, action, recorded_at, reason"
                ") VALUES (?, 'api', 'opened', ?, 'http_status')",
                (incident, monitor.utc(self.now)),
            )
            self.db.execute(
                "INSERT INTO incident_events("
                "incident_id, service, action, recorded_at, reason"
                ") VALUES (?, 'api', 'resolved', ?, 'recovered')",
                (incident, monitor.utc(self.now)),
            )
        self.db.commit()
        history = monitor.summarize(self.db, now=self.now, days=1)["incidents"]
        self.assertEqual(history[0]["id"], unresolved)
        self.assertIsNone(history[0]["resolved_at"])
        self.assertEqual(len(history), 41)

    def test_public_report_is_metadata_only(self):
        self.sample("api", self.slot, "up")
        report = monitor.summarize(self.db, now=self.now, days=1)
        content = json.dumps(report)
        for secret in ("secret", "ip_address", "hostname", "redis", "database"):
            self.assertNotIn(secret, content.lower())

    def test_origin_rejects_redirect_targets_and_embedded_credentials(self):
        for value in (
            "http://example.test", "https://u:p@example.test",
            "https://example.test/foo", "https://example.test/#secret",
        ):
            with self.assertRaises(ValueError):
                monitor.secure_origin(value)
        self.assertEqual(monitor.secure_origin("https://example.test/"), "https://example.test")


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.secret = "s" * 40
        self.body = json.dumps({
            "id": "ce0bb975-d719-41a5-8786-aa3a8ed3841f",
            "type": receiver.PROBE_EVENT,
            "data": {"probe_id": "a" * 32, "synthetic": True},
        }).encode()
        self.timestamp = 1794140000
        digest = hmac.new(
            self.secret.encode(), str(self.timestamp).encode() + b"." + self.body,
            hashlib.sha256,
        ).hexdigest()
        self.headers = {
            "X-Webhook-Timestamp": str(self.timestamp),
            "X-Webhook-Signature": "v1=" + digest,
            "X-Webhook-Id": "ce0bb975-d719-41a5-8786-aa3a8ed3841f",
            "X-Webhook-Event": receiver.PROBE_EVENT,
        }

    def test_accepts_valid_signed_test_delivery(self):
        self.assertEqual(
            receiver.verify(self.secret, self.headers, self.body, now=self.timestamp),
            ("a" * 32, "ce0bb975-d719-41a5-8786-aa3a8ed3841f"),
        )

    def test_tampering_unsigned_headers_fails_closed(self):
        for field in ("X-Webhook-Id", "X-Webhook-Event"):
            altered = {**self.headers, field: "changed"}
            self.assertIsNone(receiver.verify(self.secret, altered, self.body, now=self.timestamp))

    def test_body_signature_clock_and_type_rejected(self):
        self.assertIsNone(receiver.verify(
            self.secret, self.headers, self.body + b" ", now=self.timestamp
        ))
        self.assertIsNone(receiver.verify(
            self.secret, self.headers, self.body, now=self.timestamp + 301
        ))
        self.assertIsNone(receiver.verify(
            "wrong" * 10, self.headers, self.body, now=self.timestamp
        ))
        self.assertIsNone(receiver.verify(
            self.secret, self.headers, b"x" * 20000, now=self.timestamp
        ))


if __name__ == "__main__":
    unittest.main()
