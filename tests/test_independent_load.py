"""Staging benchmark guardrails and result classification."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops" / "reliability"))
import load_test  # noqa: E402


class BenchmarkTests(unittest.TestCase):
    def test_percentiles_use_nearest_rank_and_no_fake_values(self):
        self.assertIsNone(load_test.percentile([], 95))
        self.assertEqual(load_test.percentile([15, 10, 40, 25], 50), 15)
        self.assertEqual(load_test.percentile([15, 10, 40, 25], 95), 40)

    def test_production_and_unbounded_workloads_are_rejected(self):
        destination = "https://receiver.example.net"
        for api in (
            "https://api.hookstride.com",
            "https://api.hookstride.voteeasy.net",
            "http://api-dev.hookstride.voteeasy.net",
        ):
            with self.assertRaises(ValueError):
                load_test.validate_target(api, destination, 10, 2, 1)
        for total, concurrency, rate in ((101, 2, 1), (10, 9, 1), (10, 2, 3)):
            with self.assertRaises(ValueError):
                load_test.validate_target(
                    "https://api-dev.hookstride.voteeasy.net",
                    destination, total, concurrency, rate,
                )

    def test_safe_staging_target_is_permitted(self):
        api, receiver = load_test.validate_target(
            "https://api-dev.hookstride.voteeasy.net",
            "https://synthetic.example.net", 20, 4, 2,
        )
        self.assertTrue(api.startswith("https://"))
        self.assertNotEqual(api, receiver)

    def test_dry_run_never_calls_api_or_reads_secrets(self):
        with patch.object(load_test, "execute") as execute:
            result = load_test.main([
                "--api-origin", "https://api-dev.hookstride.voteeasy.net",
                "--receiver-origin", "https://synthetic.example.net",
                "--destination", "e5c376cb-98c7-4e72-993b-682a838848cb",
            ])
        self.assertEqual(result, 0)
        execute.assert_not_called()

    def test_actual_submit_limiter_is_shared_and_never_bursts(self):
        class Clock:
            now = 0.0

            def monotonic(self):
                return self.now

            def sleep(self, seconds):
                self.now += seconds

        clock = Clock()
        limiter = load_test.SubmissionLimiter(
            2, sleeper=clock.sleep, clock=clock.monotonic
        )
        stamps = [limiter.wait() for _ in range(4)]
        self.assertEqual(stamps, [0.0, 0.5, 1.0, 1.5])

    def test_delivery_confirmation_classification(self):
        with patch.object(load_test, "send_and_verify", return_value={
            "result": "unknown", "stage": "pending_delivery",
        }):
            result = load_test.measure(
                "https://api-dev.hookstride.voteeasy.net",
                "https://synthetic.example.net",
                "e5c376cb-98c7-4e72-993b-682a838848cb",
                "fake", "fake", seconds=1,
            )
        self.assertEqual(result["result"], "unknown")
        self.assertNotEqual(result["result"], "failed")


if __name__ == "__main__":
    unittest.main()
