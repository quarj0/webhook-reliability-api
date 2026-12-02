#!/usr/bin/env python3
"""Bounded, opt-in staging throughput probe. Never target production.

Measures externally observed acceptance and signed delivery confirmation, not
server-side queue latency. Uses an isolated test project and receiver.
"""

import argparse
import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from monitor import secure_origin
from synthetic import send_and_verify


def percentile(values, percent):
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(len(ordered) * percent / 100) - 1)
    return round(ordered[index], 2)


def strict_stage_passed(report, expected):
    """Fail closed on incomplete evidence, including recovered lost acknowledgements."""
    if type(expected) is not int or expected < 1:
        return False
    counts = {"total": expected, "accepted": expected, "delivered_confirmed": expected,
              "failed": 0, "admission_request_failures": 0, "ambiguous_acceptance": 0,
              "unknown_or_pending": 0, "receipts_recovering_lost_acceptance": 0}
    return all(type(report.get(key)) is int and report[key] == value
               for key, value in counts.items()) and all(
        type(report.get(key)) is dict and not report[key]
        for key in ("acceptance_http_failures", "acceptance_error_reasons")
    )


def validate_target(api_origin, receiver_origin, total, concurrency, rate):
    api = secure_origin(api_origin)
    receiver = secure_origin(receiver_origin)
    hostname = urlsplit(api).hostname or ""
    if not any(tag in hostname for tag in ("-dev.", "-staging.", ".staging.", "localhost")):
        raise ValueError("Load tests require an explicitly named staging/dev API origin.")
    if api == receiver:
        raise ValueError("The owned test receiver must be independent of the API origin.")
    if not 1 <= total <= 100 or not 1 <= concurrency <= 8 or not 0.1 <= rate <= 2:
        raise ValueError("Safety limits: total 1-100, concurrency 1-8, rate 0.1-2 per second.")
    return api, receiver


class SubmissionLimiter:
    """Enforce pacing at the actual API submit point across all worker threads."""

    def __init__(self, rate, *, sleeper=time.sleep, clock=time.monotonic):
        self.interval = 1.0 / rate
        self.sleeper = sleeper
        self.clock = clock
        self.lock = Lock()
        self.next_send = clock()

    def wait(self):
        with self.lock:
            now = self.clock()
            if now < self.next_send:
                self.sleeper(self.next_send - now)
            started = self.clock()
            self.next_send = started + self.interval
            return started


def measure(
    api_origin,
    receiver_origin,
    destination,
    key,
    receipt_token,
    *,
    seconds,
    limiter=None,
    opener=None,
):
    if limiter is not None:
        limiter.wait()
    started = time.monotonic()
    result = send_and_verify(
        api_origin,
        receiver_origin,
        destination,
        key,
        receipt_token,
        poll_seconds=seconds,
        opener=opener,
    )
    return {
        "result": result["result"],
        "stage": result["stage"],
        "http_status": result.get("http_status"),
        "http_error_reason": result.get("http_error_reason"),
        "acceptance_confirmed": result.get("acceptance_confirmed"),
        "acceptance_elapsed_ms": result.get("acceptance_elapsed_ms"),
        "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
    }


def execute(
    api,
    receiver,
    destination,
    key,
    token,
    *,
    total=10,
    concurrency=2,
    rate=1,
    poll_seconds=60,
    sleeper=time.sleep,
    clock=time.monotonic,
    opener=None,
):
    samples = []
    started = clock()
    limiter = SubmissionLimiter(rate, sleeper=sleeper, clock=clock)
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = []
        for _ in range(total):
            futures.append(
                pool.submit(
                    measure,
                    api,
                    receiver,
                    destination,
                    key,
                    token,
                    seconds=poll_seconds,
                    limiter=limiter,
                    opener=opener,
                )
            )
        for task in as_completed(futures):
            samples.append(task.result())
    elapsed = max(0, clock() - started)
    accepted = sum(
        x.get("acceptance_confirmed") is True or x["result"] == "delivered" for x in samples
    )
    delivered_samples = [x["elapsed_ms"] for x in samples if x["result"] == "delivered"]
    acceptance_samples = [
        x["acceptance_elapsed_ms"]
        for x in samples
        if x.get("acceptance_confirmed") is True
        and x.get("acceptance_elapsed_ms") is not None
    ]
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "environment": "isolated-staging",
        "total": total,
        "concurrency": concurrency,
        "max_submission_rate_per_second": rate,
        "accepted": accepted,
        "delivered_confirmed": len(delivered_samples),
        "failed": sum(x["result"] == "failed" for x in samples),
        "admission_request_failures": sum(
            x["result"] == "failed" and x["stage"] == "acceptance" for x in samples
        ),
        "ambiguous_acceptance": sum(
            x["result"] == "unknown" and x.get("acceptance_confirmed") is False for x in samples
        ),
        "unknown_or_pending": sum(x["result"] == "unknown" for x in samples),
        "receipts_recovering_lost_acceptance": sum(
            x["result"] == "delivered" and x.get("acceptance_confirmed") is False for x in samples
        ),
        "elapsed_seconds": round(elapsed, 3),
        "confirmed_per_second_including_drain": (
            round(len(delivered_samples) / elapsed, 3) if elapsed else None
        ),
        "acceptance_http_failures": {
            str(code): sum(x.get("http_status") == code for x in samples)
            for code in sorted({x["http_status"] for x in samples if x.get("http_status")})
        },
        "acceptance_error_reasons": {
            reason: sum(x.get("http_error_reason") == reason for x in samples)
            for reason in sorted(
                {x["http_error_reason"] for x in samples if x.get("http_error_reason")}
            )
        },
        "acceptance_elapsed_ms": {
            "sample_count": len(acceptance_samples),
            "p50": percentile(acceptance_samples, 50),
            "p95": percentile(acceptance_samples, 95),
            "p99": percentile(acceptance_samples, 99),
            "p99_9": percentile(acceptance_samples, 99.9),
        },
        "external_delivery_elapsed_ms": {
            "p50": percentile(delivered_samples, 50),
            "p95": percentile(delivered_samples, 95),
            "p99": percentile(delivered_samples, 99),
            "p99_9": percentile(delivered_samples, 99.9),
        },
        "notes": "End-to-end result includes receiver polling; pending is not terminal failure. "
        "These measurements do not establish maximum service capacity or an SLA.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-origin", required=True)
    parser.add_argument("--receiver-origin", required=True)
    parser.add_argument("--destination", required=True)
    parser.add_argument("--total", type=int, default=10)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--rate", type=float, default=1.0)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-test-only", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    try:
        api, receiver = validate_target(
            args.api_origin,
            args.receiver_origin,
            args.total,
            args.concurrency,
            args.rate,
        )
    except ValueError as exc:
        parser.error(str(exc))
    if not args.execute:
        print("Dry run: bounded synthetic deliveries only; no events created.")
        return 0
    if not args.confirm_test_only:
        parser.error("Confirm isolated staging project/receiver with --confirm-test-only.")
    key = os.environ.get("HOOKSTRIDE_TEST_API_KEY", "")
    token = os.environ.get("HOOKSTRIDE_TEST_RECEIPT_TOKEN", "")
    if not key.startswith("whrk_") or len(token) < 32:
        parser.error("Isolated test credentials are required.")
    output = execute(
        api,
        receiver,
        args.destination,
        key,
        token,
        total=args.total,
        concurrency=args.concurrency,
        rate=args.rate,
    )
    report = json.dumps(output, indent=2, sort_keys=True)
    if args.output:
        Path(args.output).write_text(report + "\n", encoding="utf-8")
    print(report)
    return 0 if strict_stage_passed(output, args.total) else 1


if __name__ == "__main__":
    sys.exit(main())
