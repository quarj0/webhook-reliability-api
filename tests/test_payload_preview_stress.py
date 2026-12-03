"""Bounded deterministic load and adversarial cases for the delivery renderer."""
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings

from apps.destinations.payload_preview import PREVIEW_ID, PREVIEW_TIME, _bounded_tree
from apps.ingress.delivery_contracts import InvalidDeliveryContract, render_body


class PayloadPreviewStressTests(SimpleTestCase):
    @override_settings(WEBHOOK_MAX_PAYLOAD_BYTES=16384)
    def test_10000_mixed_payloads_preserve_exact_rendering_and_isolation(self):
        mapping = {
            "order.reference": "payload.order_id",
            "order.total": "payload.amount",
            "metadata.event": "event.id",
            "metadata.type": "event.type",
            "metadata.constant": {"const": "fixture"},
        }

        def exercise(index):
            payload = {
                "order_id": f"order-{index}",
                "amount": 9007199254740993 + index,
                "description": "Synthetic café",
            }
            event = SimpleNamespace(
                id=PREVIEW_ID, created_at=PREVIEW_TIME,
                event_type=f"order.completed.{index}", payload=payload,
            )
            mode = ("envelope", "raw", "mapped")[index % 3]
            body = render_body(event, mode, mapping if mode == "mapped" else None)
            actual = json.loads(body)
            if mode == "raw":
                expected = payload
            elif mode == "envelope":
                expected = {
                    "id": str(PREVIEW_ID), "type": event.event_type,
                    "created_at": PREVIEW_TIME.isoformat(), "data": payload,
                }
            else:
                expected = {
                    "order": {"reference": payload["order_id"], "total": payload["amount"]},
                    "metadata": {
                        "event": str(PREVIEW_ID), "type": event.event_type,
                        "constant": "fixture",
                    },
                }
            assert actual == expected
            assert event.payload == payload
            assert len(body) <= 17408
            return index

        with ThreadPoolExecutor(max_workers=16) as workers:
            outcomes = list(workers.map(exercise, range(10000), timeout=60))
        self.assertEqual(outcomes, list(range(10000)))

    @override_settings(WEBHOOK_MAX_PAYLOAD_BYTES=16384)
    def test_mapping_amplification_and_complexity_fail_closed(self):
        event = SimpleNamespace(
            id=PREVIEW_ID, created_at=PREVIEW_TIME, event_type="fixture",
            payload={"blob": "x" * 12000},
        )
        with self.assertRaises(InvalidDeliveryContract):
            render_body(event, "mapped", {f"field{i}": "payload.blob" for i in range(24)})
        with self.assertRaises(InvalidDeliveryContract):
            render_body(event, "mapped", {"constructor": "payload.blob"})
        with self.assertRaises(InvalidDeliveryContract):
            render_body(event, "mapped", {"a": "payload.blob", "a.b": "event.id"})
        with self.assertRaises(ValueError):
            _bounded_tree([0] * 4096)
        nested = {}
        for _ in range(25):
            nested = {"nested": nested}
        with self.assertRaises(ValueError):
            _bounded_tree(nested)
        _bounded_tree({"synthetic": [1, 2, 3]})
