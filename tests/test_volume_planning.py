from unittest import TestCase

from apps.billing.continuity_pricing import planning_quote
from scripts.volume_planning import BANDS, assess, marginal_model


class PlanningTests(TestCase):
    def scenario(self, **patch):
        return assess(**{
            "events": 10_000_000, "payload_bytes": 16384, "fanout": 1,
            "attempts_milli": 1000, "peak_factor": 10, "retention_days": 90,
            "cost_cents": 98326, "fee_bps": 300, "margin_bps": 7000,
            "deployment": "dedicated", **patch,
        })

    def test_graduated_boundaries_and_single_rounding(self):
        self.assertEqual(marginal_model(10_000_000), planning_quote("custom", 10_000_000)[
            "amount_cents"
        ])
        for (edge, _), expected in zip(BANDS, (46500, 76500, 126500, 846500), strict=True):
            self.assertEqual(marginal_model(edge), expected)
            self.assertLessEqual(marginal_model(edge - 1), expected)
            if edge < 10**9:
                self.assertGreaterEqual(marginal_model(edge + 1), expected)
        self.assertEqual(marginal_model(50_000_499), 76500)
        self.assertEqual(marginal_model(50_000_500), 76501)
        self.assertIsNone(self.scenario(events=10**9 + 1)["volume_only_cents"])
        with self.assertRaises(ValueError):
            planning_quote("custom", 10_000_001)

    def test_attempts_affect_capacity_only_and_credit_steps_are_per_delivery(self):
        for size, units in [(0, 1), (65536, 1), (65537, 2), (262144, 4)]:
            a = self.scenario(payload_bytes=size, fanout=3)
            b = self.scenario(payload_bytes=size, fanout=3, attempts_milli=2000)
            self.assertEqual(a["credits"], 30_000_000 * units)
            self.assertEqual(a["volume_only_cents"], b["volume_only_cents"])
            self.assertEqual(a["attempts"] * 2, b["attempts"])
            self.assertFalse(a["above_advisory_capacity"])
            self.assertTrue(b["above_advisory_capacity"])
            self.assertFalse(b["payment_available"])

    def test_cost_and_retention_are_independent_of_candidate(self):
        result = self.scenario()
        self.assertEqual(result["cost_floor_cents"], 364171)
        self.assertEqual(result["shortfall_cents"], 364171 - 25500)
        self.assertEqual(result["peak_attempts_per_second"], 39)
        self.assertEqual(result["retained_payload_bytes"], 30_000_000 * 16384)
        pooled = self.scenario(cost_cents=6000, deployment="shared")
        self.assertEqual(pooled["shortfall_cents"], 0)
        self.assertTrue(pooled["commercial_review_required"])

    def test_reject_malformed_or_unsupported_inputs(self):
        for patch in ({"fanout": True}, {"events": -1}, {"attempts_milli": 999},
                      {"payload_bytes": 262145}, {"margin_bps": 9700}, {"cost_cents": 0},
                      {"retention_days": 361}, {"peak_factor": 1.5}, {"deployment": "other"}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.scenario(**patch)
