"""Staging benchmark guardrails and result classification."""

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops" / "reliability"))
import capacity_test  # noqa: E402
import load_test  # noqa: E402
import synthetic  # noqa: E402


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
                    destination,
                    total,
                    concurrency,
                    rate,
                )

    def test_safe_staging_target_is_permitted(self):
        api, receiver = load_test.validate_target(
            "https://api-dev.hookstride.voteeasy.net",
            "https://synthetic.example.net",
            20,
            4,
            2,
        )
        self.assertTrue(api.startswith("https://"))
        self.assertNotEqual(api, receiver)

    def test_dry_run_never_calls_api_or_reads_secrets(self):
        with patch.object(load_test, "execute") as execute:
            result = load_test.main(
                [
                    "--api-origin",
                    "https://api-dev.hookstride.voteeasy.net",
                    "--receiver-origin",
                    "https://synthetic.example.net",
                    "--destination",
                    "e5c376cb-98c7-4e72-993b-682a838848cb",
                ]
            )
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
        limiter = load_test.SubmissionLimiter(2, sleeper=clock.sleep, clock=clock.monotonic)
        stamps = [limiter.wait() for _ in range(4)]
        self.assertEqual(stamps, [0.0, 0.5, 1.0, 1.5])

    def test_delivery_confirmation_classification(self):
        with patch.object(
            load_test,
            "send_and_verify",
            return_value={
                "result": "unknown",
                "stage": "pending_delivery",
            },
        ):
            result = load_test.measure(
                "https://api-dev.hookstride.voteeasy.net",
                "https://synthetic.example.net",
                "e5c376cb-98c7-4e72-993b-682a838848cb",
                "fake",
                "fake",
                seconds=1,
            )
        self.assertEqual(result["result"], "unknown")
        self.assertNotEqual(result["result"], "failed")


    def test_go_health_and_reconciliation_identify_the_probe_client(self):
        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.status = 200
        response.headers = {"X-Hookstride-Data-Plane": "go"}
        response.read.return_value = b'{"runtime":"go"}'
        origin = "https://api-dev.hookstride.com"
        self.assertTrue(synthetic.go_is_running(opener, origin))
        health = opener.open.call_args.args[0]
        self.assertEqual(health.get_header("User-agent"), synthetic.USER_AGENT)

        event = "00000000-0000-0000-0000-000000000001"
        destination = "00000000-0000-0000-0000-000000000002"
        response.read.return_value = (
            b'{"id":"' + event.encode() + b'","endpoint":"' + destination.encode()
            + b'","event_type":"hookstride.synthetic.delivery","status":"delivered"}'
        )
        self.assertEqual(
            synthetic.reconcile_go_event(
                opener, origin, {"Authorization": "Bearer fixture"}, event, destination
            ),
            "delivered",
        )
        record = opener.open.call_args.args[0]
        self.assertEqual(record.get_header("User-agent"), synthetic.USER_AGENT)
        self.assertEqual(record.get_header("Authorization"), "Bearer fixture")


    def test_acceptance_diagnostics_never_expose_response_text(self):
        go = {"X-Hookstride-Data-Plane": "go"}
        for body, headers, expected in (
            ('{"detail":"destination is unavailable"}', go, "destination_unavailable"),
            ('{"detail":"invalid request body"}', go, "invalid_request_body"),
            ('{"detail":"sensitive value"}', go, "unclassified_go_http_error"),
            ('{"detail":["secret"]}', go, "unclassified_go_http_error"),
            ("bad request", {}, "non_go_http_error"),
            ("error code: 1010", {}, "cloudflare_client_rejected"),
            ("upstream connect error", {}, "upstream_connection"),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(synthetic.acceptance_error_reason(body, headers), expected)

    def test_load_report_identifies_failure_before_admission(self):
        with patch.object(
            load_test,
            "measure",
            return_value={
                "result": "failed", "stage": "go_runtime", "acceptance_confirmed": False,
                "acceptance_ms": None, "elapsed_ms": 1,
            },
        ):
            report = load_test.execute(
                "https://api-dev.hookstride.com", "https://receiver.example.net",
                "00000000-0000-0000-0000-000000000001", "fake", "fake",
                total=2,
            )
        self.assertEqual(report["outcome_stages"], {"go_runtime": 2})
        self.assertEqual(report["admission_request_failures"], 0)
        self.assertFalse(load_test.strict_stage_passed(report, 2))


def successful_report(total):
    return {"total": total, "accepted": total, "delivered_confirmed": total,
            "failed": 0, "admission_request_failures": 0, "ambiguous_acceptance": 0,
            "unknown_or_pending": 0, "receipts_recovering_lost_acceptance": 0,
            "acceptance_http_failures": {}, "acceptance_error_reasons": {}}


class StrictStageTests(unittest.TestCase):
    def test_all_failure_modes_reject_even_when_delivery_count_is_complete(self):
        baseline = successful_report(10000)
        self.assertTrue(load_test.strict_stage_passed(baseline, 10000))
        for field in baseline:
            for invalid in (None, True, '0', []):
                with self.subTest(field=field, invalid=invalid):
                    self.assertFalse(
                        load_test.strict_stage_passed({**baseline, field: invalid}, 10000)
                    )
            missing = dict(baseline)
            del missing[field]
            self.assertFalse(load_test.strict_stage_passed(missing, 10000))
        for field in (
            "receipts_recovering_lost_acceptance",
            "failed",
            "ambiguous_acceptance",
            "unknown_or_pending",
            "admission_request_failures",
        ):
            self.assertFalse(load_test.strict_stage_passed({**baseline, field: 1}, 10000))
        self.assertFalse(
            load_test.strict_stage_passed(
                {**baseline, "acceptance_http_failures": {"502": 1}}, 10000
            )
        )

    def test_tail_percentiles_do_not_hide_slowest_requests(self):
        samples = [1] * 9900 + [100] * 90 + [1000] * 10
        self.assertEqual(load_test.percentile(samples, 99), 1)
        self.assertEqual(load_test.percentile(samples, 99.9), 100)
        self.assertEqual(load_test.percentile(samples, 100), 1000)
        self.assertIsNone(load_test.percentile([], 99.9))


class CapacityRampTests(unittest.TestCase):
    def test_separate_capacity_budget_does_not_relax_the_pilot_guardrails(self):
        api, receiver, stages = capacity_test.plan(
            "https://api-dev.hookstride.com",
            "https://owned-receiver.example",
            [1, 5, 20, 50],
            60,
            5000,
        )
        self.assertEqual(sum(stage["total"] for stage in stages), 4560)
        self.assertEqual(stages[-1]["concurrency"], 100)
        with self.assertRaises(ValueError):
            load_test.validate_target(api, receiver, 3000, 100, 50)

    def test_capacity_still_rejects_production_unbounded_and_nonfinite_requests(self):
        for origin, rates, seconds, budget in (
            ("https://api.hookstride.com", [1], 60, 100),
            ("https://api-dev.hookstride.com", [51], 60, 5000),
            ("https://api-dev.hookstride.com", [float("nan")], 60, 5000),
            ("https://api-dev.hookstride.com", [5, 1], 60, 5000),
            ("https://api-dev.hookstride.com", [1, 1], 60, 5000),
            ("https://api-dev.hookstride.com", [20, 50], 100, 5000),
        ):
            with self.subTest(origin=origin, rates=rates), self.assertRaises(ValueError):
                capacity_test.plan(origin, "https://owned-receiver.example", rates, seconds, budget)

    def test_preflight_requires_the_exact_owned_project_before_any_usage_check(self):
        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = (
            b'{"id":"00000000-0000-0000-0000-000000000001","is_active":true}'
        )
        with self.assertRaises(ValueError):
            capacity_test.preflight(
                "https://api-dev.hookstride.com",
                "test-only",
                "00000000-0000-0000-0000-000000000002",
                100,
                opener=opener,
            )
        self.assertEqual(opener.open.call_count, 1)

    def test_ramp_stops_at_a_failed_or_pending_stage(self):
        with patch.object(
            load_test,
            "execute",
            side_effect=[
                successful_report(10),
                {**successful_report(20), "receipts_recovering_lost_acceptance": 1},
            ],
        ) as execute:
            report = capacity_test.run(
                "https://api-dev.hookstride.com",
                "https://owned-receiver.example",
                "00000000-0000-0000-0000-000000000001",
                "test-only",
                "test-only",
                [
                    {"total": 10, "rate": 1, "concurrency": 3},
                    {"total": 20, "rate": 2, "concurrency": 6},
                    {"total": 50, "rate": 5, "concurrency": 15},
                ],
            )
        self.assertFalse(report["completed_all_stages"])
        self.assertEqual(execute.call_count, 2)


if __name__ == "__main__":
    unittest.main()
