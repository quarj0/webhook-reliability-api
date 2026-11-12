#!/usr/bin/env python3
"""Bounded, opt-in signed staging soak; no production or paid allowance changes."""

import argparse
import json
import math
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import capacity_test
import load_test
from pooled_transport import PooledOpener


def plan(api, receiver, minutes, rate, budget):
    api, receiver = load_test.validate_target(api, receiver, 1, 1, 1)
    if not 10 <= minutes <= 60 or not math.isfinite(rate) or not 0.1 <= rate <= 1:
        raise ValueError("Soak limits: 10-60 minutes and 0.1-1 offered events/second.")
    total = math.ceil(minutes * 60 * rate)
    if not total <= budget <= 5000:
        raise ValueError("Planned events must fit an explicit budget of at most 5000.")
    return api, receiver, total


def checkpoint(path, report):
    target = Path(path)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target)


def run(
    api,
    receiver,
    destination,
    key,
    token,
    total,
    rate,
    output,
    opener,
    *,
    clock=time.monotonic,
    sleeper=time.sleep,
    execute=load_test.execute,
):
    started = clock()
    report = {
        "schema_version": 1,
        "environment": "isolated-staging",
        "started_at": datetime.now(UTC).isoformat(),
        "offered_rate": rate,
        "planned_events": total,
        "completed": False,
        "batches": [],
        "interpretation": "Signed synthetic confirmation over a bounded duration; "
        "not maximum capacity, production uptime or an SLA.",
    }
    checkpoint(output, report)
    submitted = 0
    while submitted < total:
        count = min(10, total - submitted)
        result = execute(
            api,
            receiver,
            destination,
            key,
            token,
            total=count,
            concurrency=min(8, count),
            rate=rate,
            poll_seconds=90,
            opener=opener,
        )
        report["batches"].append(result)
        submitted += count
        report["elapsed_seconds"] = round(clock() - started, 3)
        # Stop admission pressure on rejection/lost ack, even if the receipt
        # eventually confirmed it. Reconcile before restarting another run.
        if (
            result["delivered_confirmed"] != count
            or result["admission_request_failures"]
            or result["ambiguous_acceptance"]
            or result["acceptance_http_failures"]
        ):
            report["stop_reason"] = "Admission or confirmation needs review."
            checkpoint(output, report)
            return report
        checkpoint(output, report)
        # One schedule across batches; receipt drains cannot cause catch-up
        # bursts or reset pacing at batch boundaries.
        remaining = started + submitted / rate - clock()
        if remaining > 0:
            sleeper(remaining)
    report["completed"] = True
    report["elapsed_seconds"] = round(clock() - started, 3)
    report["confirmed"] = sum(row["delivered_confirmed"] for row in report["batches"])
    checkpoint(output, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("api-origin", "receiver-origin", "destination", "project", "output"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--minutes", type=int, default=30)
    parser.add_argument("--rate", type=float, default=0.5)
    parser.add_argument("--event-budget", type=int, default=1000)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-isolated-capacity", action="store_true")
    args = parser.parse_args()
    try:
        api, receiver, total = plan(
            args.api_origin, args.receiver_origin, args.minutes, args.rate, args.event_budget
        )
        import uuid

        uuid.UUID(args.project)
        uuid.UUID(args.destination)
    except ValueError as exc:
        parser.error(str(exc))
    if not args.execute:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "minutes": args.minutes,
                    "rate": args.rate,
                    "planned_events": total,
                }
            )
        )
        return 0
    if not args.confirm_isolated_capacity:
        parser.error("Explicit isolated-staging confirmation is required.")
    key = os.getenv("HOOKSTRIDE_TEST_API_KEY", "")
    token = os.getenv("HOOKSTRIDE_TEST_RECEIPT_TOKEN", "")
    if not key.startswith("whrk_") or len(token) < 32:
        parser.error("Separate staging API key and receipt token are required.")
    os.umask(0o077)
    try:
        with PooledOpener() as opener:
            capacity_test.preflight(api, key, args.project, total, opener=opener)
            result = run(
                api, receiver, args.destination, key, token, total, args.rate, args.output, opener
            )
    except Exception as exc:
        print(json.dumps({"result": "stopped", "error_class": type(exc).__name__}))
        return 1
    print(
        json.dumps(
            {
                "completed": result["completed"],
                "elapsed_seconds": result["elapsed_seconds"],
                "batches": len(result["batches"]),
            }
        )
    )
    return 0 if result["completed"] else 1


if __name__ == "__main__":
    sys.exit(main())
