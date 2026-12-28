"""Lost HTTP acceptance acknowledgements must not be reported as lost deliveries."""

import hmac
import json
import sys
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops" / "reliability"))
import load_test  # noqa: E402
import synthetic  # noqa: E402
from pooled_transport import PooledOpener  # noqa: E402

EVENT_ID = "00000000-0000-0000-0000-000000000001"
DESTINATION = "00000000-0000-0000-0000-000000000002"
GO = {"X-Hookstride-Data-Plane": "go"}


class CapacityTransportTests(unittest.TestCase):
    def test_verified_receipt_recovers_a_lost_acceptance_acknowledgement(self):
        def server(request):
            if request.url.path == "/api/v2/health/":
                return httpx.Response(200, headers=GO, json={"runtime": "go"})
            if request.method == "POST":
                raise httpx.ReadTimeout("response lost after durable acceptance")
            if request.url.path == f"/api/v2/events/{EVENT_ID}/":
                return httpx.Response(200, headers=GO, json={
                    "id": EVENT_ID, "endpoint": DESTINATION,
                    "event_type": synthetic.EVENT_TYPE, "status": "delivered",
                })
            return httpx.Response(
                200, json={"received": True, "event_id": EVENT_ID, "verified": True}
            )

        with PooledOpener(transport=httpx.MockTransport(server)) as opener:
            result = synthetic.send_and_verify(
                "https://api-dev.example.com",
                "https://receiver.example.com",
                DESTINATION,
                "test-only",
                "test-only",
                opener=opener,
            )
        self.assertEqual(result["result"], "delivered")
        self.assertFalse(result["acceptance_confirmed"])
        self.assertEqual(result["event_id"], EVENT_ID)

    def test_unverified_receipt_cannot_recover_an_unknown_acceptance(self):
        def server(request):
            if request.url.path == "/api/v2/health/":
                return httpx.Response(200, headers=GO, json={"runtime": "go"})
            if request.method == "POST":
                raise httpx.ReadTimeout("ambiguous")
            return httpx.Response(200, json={"received": True, "event_id": EVENT_ID})

        with PooledOpener(transport=httpx.MockTransport(server)) as opener:
            result = synthetic.send_and_verify(
                "https://api-dev.example.com",
                "https://receiver.example.com",
                DESTINATION,
                "test-only",
                "test-only",
                opener=opener,
            )
        self.assertNotEqual(result["result"], "delivered")

    def test_known_event_id_must_match_even_when_the_receiver_claims_verified(self):
        def server(request):
            if request.url.path == "/api/v2/health/":
                return httpx.Response(200, headers=GO, json={"runtime": "go"})
            if request.method == "POST":
                return httpx.Response(201, headers=GO, json={"id": EVENT_ID})
            return httpx.Response(
                200, json={"received": True, "event_id": DESTINATION, "verified": True}
            )

        with PooledOpener(transport=httpx.MockTransport(server)) as opener:
            result = synthetic.send_and_verify(
                "https://api-dev.example.com",
                "https://receiver.example.com",
                DESTINATION,
                "test-only",
                "test-only",
                opener=opener,
            )
        self.assertEqual(result["stage"], "receipt_mismatch")
        self.assertTrue(result["acceptance_confirmed"])

    def test_rejection_is_classified_and_redirects_never_forward_authorization(self):
        requests = []

        def server(request):
            if request.url.path == "/api/v2/health/":
                return httpx.Response(200, headers=GO, json={"runtime": "go"})
            requests.append(str(request.url))
            return httpx.Response(503, json={"detail": "unavailable"})

        with PooledOpener(transport=httpx.MockTransport(server)) as opener:
            result = synthetic.send_and_verify(
                "https://api-dev.example.com",
                "https://receiver.example.com",
                DESTINATION,
                "test-only",
                "test-only",
                opener=opener,
            )
        self.assertEqual(result["http_status"], 503)
        self.assertEqual(result["stage"], "acceptance")
        self.assertEqual(len(requests), 1)
        self.assertNotIn("test-only", json.dumps(result))
        requests.clear()

        def redirect(request):
            if request.url.path == "/api/v2/health/":
                return httpx.Response(200, headers=GO, json={"runtime": "go"})
            requests.append(str(request.url))
            return httpx.Response(302, headers={"Location": "https://untrusted.example/"})

        with PooledOpener(transport=httpx.MockTransport(redirect)) as opener:
            redirected = synthetic.send_and_verify(
                "https://api-dev.example.com",
                "https://receiver.example.com",
                DESTINATION,
                "test-only",
                "test-only",
                opener=opener,
            )
        self.assertEqual(redirected["stage"], "acceptance")
        self.assertEqual(requests, ["https://api-dev.example.com/api/v2/events/"])

    def test_go_probe_reconciles_an_independently_verified_receipt(self):
        go = {"X-Hookstride-Data-Plane": "go"}
        paths = []

        def server(request):
            paths.append(request.url.path)
            if request.url.path == "/api/v2/health/":
                self.assertNotIn("Authorization", request.headers)
                return httpx.Response(200, headers=go, json={"runtime": "go"})
            if request.method == "POST":
                return httpx.Response(201, headers=go, json={"id": EVENT_ID})
            if request.url.host == "receiver.example.com":
                return httpx.Response(
                    200, json={"received": True, "event_id": EVENT_ID, "verified": True}
                )
            return httpx.Response(200, headers=go, json={
                "id": EVENT_ID, "endpoint": DESTINATION, "event_type": synthetic.EVENT_TYPE,
                "status": "delivered",
            })

        with PooledOpener(transport=httpx.MockTransport(server)) as opener:
            result = synthetic.send_and_verify(
                "http://127.0.0.1:8089",
                "https://receiver.example.com",
                DESTINATION,
                "test-only",
                "test-only",
                opener=opener,
                require_go=True,
            )
        self.assertEqual(result["stage"], "go_reconciled")
        self.assertEqual(result["event_id"], EVENT_ID)
        self.assertEqual(paths[-1], f"/api/v2/events/{EVENT_ID}/")

    def test_sanitized_public_release_reconciles_and_rejects_foreign_edge(self):
        release = {"X-Hookstride-API-Release": "abc1234"}
        paths = []

        def server(request):
            paths.append(request.url.path)
            if request.url.path == "/api/v2/health/":
                return httpx.Response(200, headers=release, json={
                    "status": "ok", "runtime": "go", "api_version": "v2",
                })
            if request.method == "POST":
                return httpx.Response(201, headers=release, json={"id": EVENT_ID})
            if request.url.host == "receiver.example.com":
                return httpx.Response(200, json={
                    "received": True, "event_id": EVENT_ID, "verified": True,
                })
            return httpx.Response(200, headers=release, json={
                "id": EVENT_ID, "endpoint": DESTINATION,
                "event_type": synthetic.EVENT_TYPE, "status": "delivered",
            })

        with PooledOpener(transport=httpx.MockTransport(server)) as opener:
            result = synthetic.send_and_verify(
                "https://api.hookstride.com", "https://receiver.example.com",
                DESTINATION, "test-only", "test-only", opener=opener,
            )
        self.assertEqual(result["stage"], "go_reconciled")
        self.assertEqual(paths.count("/api/v2/events/"), 1)
        paths.clear()
        with PooledOpener(transport=httpx.MockTransport(server)) as opener:
            result = synthetic.send_and_verify(
                "https://foreign.example", "https://receiver.example.com",
                DESTINATION, "test-only", "test-only", opener=opener,
            )
        self.assertEqual(result["stage"], "go_runtime")
        self.assertEqual(paths, ["/api/v2/health/"])

    def test_legacy_probe_mode_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "retired"):
            synthetic.send_and_verify(
                "https://api-dev.example.com", "https://receiver.example.com",
                DESTINATION, "test-only", "test-only", require_go=False,
            )

    def test_go_probe_does_not_submit_to_django(self):
        def server(request):
            self.assertEqual(request.url.path, "/api/v2/health/")
            return httpx.Response(200, json={"status": "ok"})

        with PooledOpener(transport=httpx.MockTransport(server)) as opener:
            result = synthetic.send_and_verify(
                "https://api-dev.example.com",
                "https://receiver.example.com",
                DESTINATION,
                "test-only",
                "test-only",
                opener=opener,
                require_go=True,
            )
        self.assertEqual(result["stage"], "go_runtime")

    def test_go_inbound_reconciles_the_dispatched_event_and_signed_probe(self):
        go = {"X-Hookstride-Data-Plane": "go"}
        source_id = "00000000-0000-0000-0000-000000000003"
        inbound_receipt_id = "00000000-0000-0000-0000-000000000004"
        secret = "test-inbound-secret"
        probe = ""

        def server(request):
            nonlocal probe
            if request.url.path == "/api/v2/health/":
                return httpx.Response(200, headers=go, json={"runtime": "go"})
            if request.method == "POST":
                self.assertEqual(request.url.path, f"/ingest/v2/{source_id}/")
                self.assertNotIn("Authorization", request.headers)
                stamp = request.headers["X-Webhook-Timestamp"].encode()
                digest = hmac.digest(secret.encode(), stamp + b"." + request.content, "sha256")
                self.assertEqual(request.headers["X-Webhook-Signature"], "sha256=" + digest.hex())
                body = json.loads(request.content)
                self.assertEqual(body["id"], body["probe_id"])
                self.assertEqual(body["type"], synthetic.EVENT_TYPE)
                probe = body["probe_id"]
                return httpx.Response(200, headers=go, json={
                    "id": inbound_receipt_id, "event_type": synthetic.EVENT_TYPE,
                    "routed": 1, "duplicate": False,
                })
            if request.url.host == "receiver.example.com":
                self.assertEqual(request.url.path, f"/receipts/{probe}")
                return httpx.Response(200, json={
                    "received": True, "event_id": EVENT_ID, "verified": True,
                })
            self.assertEqual(request.url.path, f"/api/v2/events/{EVENT_ID}/")
            return httpx.Response(200, headers=go, json={
                "id": EVENT_ID, "endpoint": DESTINATION, "event_type": synthetic.EVENT_TYPE,
                "status": "delivered", "payload": {"probe_id": probe},
            })

        with PooledOpener(transport=httpx.MockTransport(server)) as opener:
            result = synthetic.send_and_verify(
                "https://go-staging.example.com", "https://receiver.example.com",
                DESTINATION, "test-only", "test-only", opener=opener, require_go=True,
                inbound_source=source_id, inbound_secret=secret,
            )
        self.assertEqual(result["stage"], "go_reconciled")
        self.assertTrue(result["acceptance_confirmed"])
        self.assertEqual(result["event_id"], EVENT_ID)
        self.assertNotIn(secret, json.dumps(result))

    def test_go_probe_http_origin_is_limited_to_explicit_loopback(self):
        self.assertEqual(
            synthetic.probe_api_origin("http://127.0.0.1:8089", True), "http://127.0.0.1:8089"
        )
        for invalid in ("http://api-dev.example.com:8089", "http://127.0.0.1:8089/a"):
            with self.assertRaises(ValueError):
                synthetic.probe_api_origin(invalid, True)

    def test_public_go_base_is_allowed_only_for_go_probes(self):
        base = "https://api-dev.example.com/go"
        self.assertEqual(synthetic.probe_api_origin(base + "/", True), base)
        with self.assertRaises(ValueError):
            synthetic.probe_api_origin(base, False)
        with self.assertRaises(ValueError):
            synthetic.probe_api_origin(base + "?extra=1", True)
        with self.assertRaises(ValueError):
            load_test.validate_target(base, "https://api-dev.example.com", 1, 1, 1, require_go=True)
