"""Lost HTTP acceptance acknowledgements must not be reported as lost deliveries."""

import json
import sys
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops" / "reliability"))
import synthetic  # noqa: E402
from pooled_transport import PooledOpener  # noqa: E402

EVENT_ID = "00000000-0000-0000-0000-000000000001"
DESTINATION = "00000000-0000-0000-0000-000000000002"


class CapacityTransportTests(unittest.TestCase):
    def test_verified_receipt_recovers_a_lost_acceptance_acknowledgement(self):
        def server(request):
            if request.method == "POST":
                raise httpx.ReadTimeout("response lost after durable acceptance")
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
            if request.method == "POST":
                return httpx.Response(201, json={"id": EVENT_ID})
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
        self.assertEqual(requests, ["https://api-dev.example.com/api/v1/events/"])
